# Exit codes

Identify the source first. An agent command, a round and a GPU job can each
produce a different exit code. The [quick reference](#6-quick-reference-what-to-suspect-first)
maps common symptoms to the next check.

A matching in-container sentinel signals round completion. The SDK uses the
exit code, timeout flag, output and workspace changes to classify the round.
The host gate uses official scores and the flow's exit reason. See the
[flow SDK](flow_abstraction.md) for how those pieces fit together.

## 1. Where the coding-agent CLI is invoked

**There is exactly one place**: `TaskHandle.round()`
(`src/hiker/flow/base.py`) -> `agent.driver.run()`
(`src/hiker/flow/drivers/__init__.py`). Every flow under `flows/` (including
those under `ralph_loop_variants/`) goes through it; there is no second path.

Container mode (real agents) has **two phases** with entirely different rc
sources.

### 1.1 Phase 1: launch with `docker exec -d` (synchronous, 120 s timeout)

| rc | Meaning | Source |
|---|---|---|
| `0` | launched; proceed to phase 2 | `Driver.run()` |
| `127` | `docker exec` returned non-zero (container missing / wrong name / daemon unreachable) **or** raised `OSError` / `SubprocessError` | `Driver.run()` |

Note: **any** non-zero docker exit code is normalized to `127`. The original
code does not reach the rc; it is only written to the round log, as a
`[driver]` line reporting that the `docker exec` launch failed (with the first
500 bytes of stderr) or that the launch raised an exception.

To find out why a round got 127, read the first lines of
`logs/round-NNN-<agent>.log`; the rc alone cannot tell "the container is gone"
from "the docker client crashed".

### 1.2 Phase 2: `_await()` reads the in-container sentinel line

The driver feeds the CLI through stdin. Claude Code and Codex read the saved
`.prompt.md` file. Antigravity reads one NDJSON message from `.stdin.jsonl`.
The container wrapper runs the following sequence (shown as pseudocode).

```text
echo $$ > <pid file>
<agent CLI ...> < <stdin file> >> <log> 2>&1
rc=$?
echo "### hiker round end rc=$rc nonce=<per-round random string>" >> <log>
```

| rc | Meaning |
|---|---|
| `<the CLI's own exit code>` | parsed from `### hiker round end rc=$N nonce=<per-round random string>` (`_end_re()` matches the whole line; sentinels with a different nonce are ignored - an agent echoing an old round's log once got its stale sentinel mistaken for the end of the current round). **The claude / codex / agy CLI exit code is passed through unchanged** |
| `124` | round timeout -> `_kill()` reaps -> returns `(124, True)` |

The sentinel answers two questions `docker exec -d` cannot: whether the
process inside the container **has actually finished**, and its exit code. It
also covers the ~200 ms visibility lag of bind mounts from container to host:
if the sentinel is visible, all log output before it has reached the host too.

`_kill()` **does not change rc**; if it cannot confirm that the process died,
it appends a warning line to the log saying that the in-container pid could
not be confirmed killed after the timeout and may still be running.

When you see that line, check inside the container by hand; otherwise an
orphaned process may keep spending tokens.

### 1.3 Non-container mode (only `ScriptDriver`)

A zero-cost host-side smoke test that never enters the container
(`Driver.run()` explicitly excludes `name == "script"` even if
`agent_defaults` carries a `container` field). It runs `subprocess.run`
directly:

| rc | Meaning |
|---|---|
| `124` | `subprocess.TimeoutExpired` (minimum timeout 30 s: `timeout=max(30.0, timeout)`) |
| `127` | `OSError` (script missing, etc.) |
| other | the script's own rc |

### 1.4 Exit codes of the claude / codex / agy CLIs themselves

hiker **neither interprets nor distinguishes** them: the sentinel passes them
through, and `classify()` treats any `rc != 0` as `apifail` (next section). To
learn what actually happened in a claude round, read the `subtype` /
`is_error` of the last `type=result` event in the round log, which carries
much more information than rc.

## 2. rc -> kind: the only consumer of rc

`classify(rc, output, *, timed_out, changed)` in `src/hiker/flow/budget.py`:

```
timed_out=True                    -> TIMEOUT    (rc is always 124)
rc != 0  or  empty output         -> APIFAIL    <- 127, CLI 1/2/any non-zero all collapse here
rc == 0 and is_stream_json(text)  -> last type=result event:
                                       is_error true / subtype != "success" / no result event at all -> APIFAIL
                                       otherwise -> changed ? OK : IDLE
rc == 0 and is_agy_stream_json(text) -> last event=result payload:
                                       missing or status other than SUCCESS -> APIFAIL
                                       otherwise -> changed ? OK : IDLE
rc == 0 and plain text (codex/script) -> _API_HINTS keyword and whole text < 2000 B -> APIFAIL
                                       otherwise -> changed ? OK : IDLE
```

The four kinds are defined in `budget.py`: `OK / IDLE / APIFAIL / TIMEOUT`.

**Antigravity** can exit zero while waiting for permission. For agy check
`result.status` on the last `event=result` record. `WAITING` counts as APIFAIL.

**Claude Code and Codex** use different checks. Claude Code
rounds (always `--output-format stream-json --verbose`) are judged by the
structured `result` event; codex rounds still use the "keyword + whole text
< 2000 bytes" heuristic, and since codex transcripts are typically
80-100 KB, the length condition almost never matches - **API failures in codex
rounds are caught only when the CLI itself exits non-zero**.

Keep the driver and classifier in sync. The old heuristic applied to NDJSON never
matches, so failed rounds would be classified `ok`/`idle` and the flow would
neither back off nor lower effort. The split is done by
`budget.is_stream_json()` (it looks only at the first 40 lines for a line that
parses as a dict with a `type` field).

### 2.1 Consequences of each kind

| kind | Backoff | Effort degrade / restore | Counted in | Triggers flow stop |
|---|---|---|---|---|
| `OK` | - | restored to the configured value if it was lowered | `rounds_with_progress`; resets `fail_streak` / `idle_streak` | - |
| `IDLE` | - | restored to the configured value if it was lowered | `rounds_idle`; `idle_streak += 1`; resets `fail_streak` | `idle_streak >= max_idle` -> converged (threshold differs per flow; `*/critic` and `goal_cuda` never converge, see [`flow_abstraction.md`](flow_abstraction.md)) |
| `APIFAIL` | `30 * 2^(streak-1)` s, capped at 600 s | from `fail_streak >= 2`, one step down `max -> high -> medium -> low` | `infra_failures`; `fail_streak += 1`; resets `idle_streak` | `fail_streak >= max_infra_streak` (default 5; 30 for `*/critic` / `goal_cuda`) -> infra_failure |
| `TIMEOUT` | **none** | **none** (and no restore: `fail_streak` is not reset) | `rounds_timeout`; `fail_streak += 1`; resets `idle_streak` | can reach `max_infra_streak` even without APIFAIL |

A timeout resets the idle streak and increments the agent's failure streak.
A flow checking that streak can stop after repeated timeouts alone. A scheduled
stage cutoff in the lowering flows is an exception. The flow subtracts that
timeout from the failure streak. The separate `rounds_timeout` count remains.

The default cap is half the task budget. Two full-length serial rounds can
consume it, while short rounds allow more turns. Check `changed` and the ledger
before interpreting a timeout as lost work.

Backoff sleeps `min(wait, budget.remaining)` - it never overruns the budget.

## 3. `hiker` subcommands used by the agent (`src/hiker/cli/main.py`)

These rcs **do not directly become the round rc** (unless they happen to be
the last command of the agent's shell), but they are the error codes the agent
itself sees, and what prompts should teach it to read.

| Command | rc | Meaning | Source |
|---|---|---|---|
| `selftest` | `0` | evaluation `status == "ok"` | `cmd_selftest` |
| | `3` | evaluation `status != "ok"` | `cmd_selftest` |
| `eval` | `0` / `3` | same as above | `cmd_eval` |
| `submit` | `0` | pre-check selftest passed and the submission was queued (with `--wait`, the rc of `_wait`) | `cmd_submit` |
| | `4` | **submission rejected**: quota exhausted, or less than `min_interval_seconds` since the last submission. Checked three times: **before** the pre-check selftest (so no GPU is wasted), before the commit (under the lock), and before enqueueing (under the lock, in case another agent on the same task used the quota during the pre-check); a host-side rejection in the outbox reply also maps here | `_reject_quota` (called from `cmd_submit`) |
| | `5` | `git commit` failed (still failing after 6 backoff retries) | `cmd_submit` |
| | `6` | **pre-check selftest failed**: a quick (or `--precheck full`) selftest of the just-committed snapshot on the eval image returned `status != ok`, had zero workloads, or some workload failed; or the snapshot could not be created. **Not queued, not charged**; the commit stays in git | `cmd_submit` / `_precheck` |
| | `7` | **the host did not process the outbox request** (only inside the agent container): no reply within `OUTBOX_REPLY_TIMEOUT` (120 s). If the message says the request was withdrawn, it was definitely **not queued and not charged**; if it says the outcome is unknown, the host claimed it but did not reply - check with `hiker status`. Usually the launcher (its broker thread) is not running | `cmd_submit` |
| `status <ticket>` | `0` | `state=DONE`, prints verdict / score | `_print_ticket` |
| | `1` | no such ticket | `_print_ticket` |
| | `2` | not DONE yet (PENDING / RUNNING), or `--wait` timed out | `_print_ticket` / `_wait` |
| `gpu-run` | `<GPU-side rc>` | **passed through**, see next section | `cmd_gpu_run` |
| | `2` | empty command (usage error) | `cmd_gpu_run` |
| `new <flow>` | `2` | unknown flow name | `cmd_new` |
| | `2` | invalid `--slug` (letters / digits / `. _ -` only, must start with a letter or digit, at most 64 characters) | `cmd_new` |
| any subcommand | `1` | `find_task_dir()` finds no `task/manifest.json` in the cwd or its parents (and neither `--task-dir` nor `HIKER_TASK_DIR` is set) -> `sys.exit(str)` | `find_task_dir` |

`submit`'s `4` / `5` / `6` / `7` deliberately avoid 1/2/3, so an agent's script
can tell "blocked by quota" (retry later), "git itself is broken" (fix the
workspace first) and "this code does not even pass selftest" (run
`hiker selftest`, read the details, fix, then submit) apart.

## 4. The GPU broker layer

The rc of `hiker gpu-run` comes unchanged from the daemon
(`src/hiker/gpu_runner/daemon.py`) or from the local fallback (`client.py`):

| rc | Meaning | Source |
|---|---|---|
| `2` | empty command / unknown policy / unknown purpose (only `eval` / `dev`) | `daemon.handle` |
| `124` | exec timeout (got a GPU but ran out of time, `timed_out=True`); or the lease wait reached `wait_timeout` (never got a GPU: `gpu=None`, `timed_out=False`), see below | `runner._run_docker` / `runner.execute`; `daemon.handle` / `client.gpu_run` |
| `125` | internal daemon error (including a `HIKER_GPU`-forced GPU outside the allowed range); the client could not reach the socket / protocol error / response missing fields | `daemon._Handler`; `client._remote_run` |
| `126` | **out of bounds**: `stdout_path` / cwd not under an allowed root, or an `extra_mount` outside this task's directory | `daemon._Handler` (raised by `_check_path` / `_check_mount`) |
| `127` | `docker create` / `docker start` failed (including a stuck docker CLI), or `OSError` | `runner._run_docker` / `runner.execute` |
| other | the exit code of the command inside the exec container | `daemon.handle`; `runner._run_docker` / `runner.execute` |

**`124` has two sources, distinguished by `gpu` / `timed_out`**: the command
ran on a GPU but timed out (`timed_out=True`, `gpu` set), or no GPU lease was
obtained within `wait_timeout` (default 3600 s; `gpu=None`,
`timed_out=False`, and `error` carries the lease-timeout message). `lease()`
is a context manager whose `TimeoutError` is raised **on entering the `with`**,
so both `client.gpu_run()` and the daemon wrap
`ExitStack.enter_context(lease(...))` in the `try`. (Older versions placed the
`except` before entering the `with`, where it could never fire: socket requests
fell through to the daemon's catch-all as **`125`**, host-side official
evaluations bubbled up to the broker as a ticket with `status=error`, and a
seed evaluation aborted the whole run.) When the evaluator receives it, its
`error` notes that the evaluator produced no output with rc=124 and includes
the `gpu_run` lease-timeout message. The official evaluation ticket still gets
an `eval_status=error` ledger row - **charged against the quota, no score**
(see [`submit_and_gpu.md`](submit_and_gpu.md) sections 1.3 / 2.3). **The
socket path requires a restarted `hiker-gpud`**; an old daemon still answers
125.

### 4.1 Recurring pitfalls

**`rc=126` means out of bounds, not a vague "permission denied".** A past
incident: the benchmark root was hard-coded in two places in
`gpu_runner/runner.py` and did not follow the move of the benchmark into the
`bench_repo/` submodule. The `extra_mount` declared by the evaluator
(`bench_repo/data/benchmark/<category>`) was then under neither an `--allow`
root nor a fixed read-only root, the daemon rejected it, and every
`hiker selftest` returned "evaluator produced no output (rc=126)". **The
official evaluation path was unaffected** (it used staged task files), so
`summary.tsv`, `submissions.csv` and seed scores all looked fine; the only
symptom was that agents never got selftest results and were working blind. The
two hard-codes are now a single `runner.bench_src()`. To look for this class of
problem, grep the evaluation logs under `runs/*/tasks/*/evals/` for the
daemon's rejection messages (`not under an allowed root` / `not under this
task directory`, in whatever wording the daemon currently uses).

**`rc=127` usually means an extra `--`.** The `cmd` of `gpu-run` is
`argparse.REMAINDER`, so `hiker gpu-run -- ncu ...` passes `--` verbatim into
the exec container, producing `hiker-dev: line 2: --: command not found`
(`gpu-run` uses the dev wrapper by default; commands recognized as evaluations
go through the image entrypoint and report
`/entrypoint.sh: --: command not found`). It looks like "command not found",
but it is just an extra `--`. **Do not write `--` after `hiker gpu-run`** (a
`--` belonging to the command itself is fine, since it comes after REMAINDER
starts). The other `127` comes from `docker create/start` failing in
`runner.py`; the two are told apart by whether stdout contains any container
output.

Another one: `gpu-run -o` needs an **absolute path**. A relative path is
resolved against the cwd of the `hiker-gpud` process (not yours), and the
daemon rejects it as a `stdout_path` outside the allowed roots -> also `126`.
Without `-o` the output is **not collected at all** (`dump()` in `runner.py`
returns immediately when there is no `stdout_path`); always pass
`-o $PWD/out.txt` when debugging.

## 5. Other places that produce an rc

**`vcs.git()` (`src/hiker/flow/vcs.py`)** returns `(rc, combined stdout+stderr)`:

| rc | Meaning |
|---|---|
| `127` | `OSError` / `SubprocessError` (git not executable, or exceeded 120 s) |
| other | git's own rc |

When it hits `.git/index.lock` (output contains `index.lock` /
`Unable to create` / `another git process`) it **retries with backoff, 6
attempts**, sleeping `uniform(0.05, 0.3) * (i+1)` seconds; only after the
retries are exhausted is the last rc returned. This is why two `live_weave`
agents committing concurrently survive - backoff rather than mutual exclusion,
so the agents still never coordinate.

**The launcher itself**: `os._exit(130)`. On SIGINT/SIGTERM it first destroys
the run's container, stops the broker and merges the ledgers, then exits hard.
`os._exit` instead of raising is deliberate: worker threads may be blocked on
an agent round, and a normal exit would wait for
`ThreadPoolExecutor.shutdown(wait=True)` - pressing stop would not stop
anything.

## 6. Quick reference: what to suspect first

| You see | Check first |
|---|---|
| round `rc=124 kind=timeout` | **Normal.** By default each round is half the total budget; running to the cap and being killed is routine |
| round `rc=127 kind=apifail` | Does the container still exist? `docker ps \| grep hiker-run-`; read the `[driver]` launch-failure line at the top of the round log |
| round `rc=0 kind=apifail` | Check the Claude result for `is_error`, the agy result for a non-`SUCCESS` status, or the log for empty output |
| round `kind=idle` although the agent clearly did work | The changes landed outside `submit/` (`tree_fingerprint` only looks at `submit/`) |
| `selftest` reports `rc=126` | Mount out of bounds, see section 4.1; after changing `runner.py` you **must restart `hiker-gpud`** |
| `gpu-run` reports `rc=127` | An extra `--` |
| `gpu-run` / `selftest` reports `rc=124` | Read `error`: a lease-timeout message means it waited the full hour and never got a GPU; otherwise the command itself timed out |
| `gpu-run` reports `rc=125` | `hiker-gpud` not running / wrong socket path; `HIKER_GPU` outside the allowed GPU range; an old, not-yet-restarted daemon also answers 125 after a full lease wait (see its `daemon.log`) |
| `submit` reports `rc=4` | Quota or minimum interval; check remaining quota with `hiker status` |
| `submit` reports `rc=5` | The workspace's git is broken; run `git status` inside the container |
| `submit` reports `rc=7` | Nobody is draining the outbox: is the launcher still alive (does `broker.log` show the outbox being collected)? A hand-started debug container has no broker; this is expected there |
| `submit` reports `rc=6` | The pre-check selftest failed; not queued, not charged. Read the last row of `ledger/selftest.csv` (`msg` starts with `submit precheck:`, `commit` is the checked snapshot) and the matching `evals/selftest-*/detail.csv`. The eval image has CuTe DSL 4.4.2; APIs that only exist in the agent image's 4.6.3 fail here |
