# Pitfalls

Every entry here was hit in practice. Most of them do not crash anything: they quietly
waste budget, corrupt a comparison or make a score untrustworthy. Each entry is
**symptom -> cause -> what to do / where it is handled**. Architecture and invariants are
in [DESIGN.md](../DESIGN.md) and [AGENTS.md](../AGENTS.md). Exit codes are in
[`return_code.md`](return_code.md).

A general rule first: **long-running processes keep the code they started with.** A fix in
`gpu_runner/` reaches socket requests only after `hiker-gpud` is restarted; a fix in the
launcher, broker, flow layer or drivers reaches only runs started afterwards. Before
restarting the daemon, wait until the number of `request` lines in its `daemon.log` equals
the number of `done` lines, so no in-flight GPU request is cut off.

Contents:

1. [Agent driver and sentinels](#1-agent-driver-and-sentinels)
2. [Docker and bind mounts](#2-docker-and-bind-mounts)
3. [GPU sharing and evaluation reliability](#3-gpu-sharing-and-evaluation-reliability)
4. [Images and toolchains](#4-images-and-toolchains)
5. [Profiling artifacts and disk](#5-profiling-artifacts-and-disk)
6. [Host setup](#6-host-setup)
7. [GPU clocks](#7-gpu-clocks)
8. [Scoring and ledger traps](#8-scoring-and-ledger-traps)
9. [Flow behaviors](#9-flow-behaviors)
10. [claude `/goal` mode](#10-claude-goal-mode)
11. [Ascend 910C](#11-ascend-910c)

---

## Design checks

- **Acceptance.** Comparing file hashes alone can repeatedly retry a converged
  task or accept a slower kernel. Check the official ledger and gate verdict
  even if `kernel.py` changed. A failed evaluation can still leave a commit.
- **Restarts.** A counter held only in process memory resets on restart.
  Inspect `state.json` before resuming an aborted run.
- **Handoffs.** Appending every round log to the task brief forces each new
  session to reread the full history. Keep the brief stable and use `state/`
  for conclusions and next steps. Check `state_bytes` in `flow.log` for growth.
- **Cross-layer assumptions.** Parsing a private log format makes a launcher
  depend on one flow's wording. Use `flow_result.json` and the official ledger.
  Keep mount points outside the benchmark tree and use a common lease directory
  so independent launchers coordinate GPU access.

## 1. Agent driver and sentinels

**`docker exec` returns immediately, swallows output and distorts rc.**
- Symptom: a synchronous driver judged every round "no change" after a few seconds,
  declared convergence after three rounds, and left dozens of agent processes running in the
  container, still spending tokens.
- Cause: in this setup `docker exec` does not block and does not report the real exit code.
- Handled by: the driver launches with `docker exec -d` and waits for a sentinel line written
  inside the container, `### hiker round end rc=$N nonce=<per-round random string>`
  (`flow/drivers/__init__.py`, whose header comments describe the incident). **Never infer
  completion from rc**; to learn container state, write a file inside the container and read
  it on the host, never trust stdout.

**An echoed old sentinel ends the current round early.**
- Symptom: a round is classified (e.g. as apifail) after a few minutes while the agent
  process is still alive; nobody enforces its timeout and the next round starts in the same
  workspace, so two agents run concurrently for a while.
- Cause: the agent `cat`-ed another round's log, and the echoed sentinel landed in the
  current log.
- Handled by: the sentinel carries a per-round nonce and is matched as a whole line
  (`_end_re(nonce)`); `tests/test_drivers.py::test_await_ignores_echoed_foreign_sentinel`.
- Consequence for manual repair: a sentinel appended by hand must carry the nonce. The nonce
  is not written to the log; it exists only in the outer `bash -lc` command line
  (`docker exec <container> cat /proc/<pid>/cmdline`). If you monitor runs, save the nonce
  while the outer bash is alive. To end a round whose agent died without a sentinel:
  `printf '\n### hiker round end rc=143 nonce=%s\n' <nonce> >> <round log>` (the leading
  newline keeps it off a half-written last line). Without the nonce the flow waits until the
  round timeout.

**The agent kills itself with `pkill -f`.**
- Symptom: zero agent processes in the container, no sentinel, and the flow waits for the
  full round timeout.
- Cause: the prompt used to be on the command line, so an agent running
  `pkill -f '<pattern>'` matched the outer bash and its own CLI.
- Handled by: the prompt is written to `logs/round-NNN-<agent>.prompt.md` and fed on stdin
  (`Driver._prompt_off_argv()`; codex reads `-`, claude `-p` without a body);
  `tests/test_drivers.py::test_prompt_off_argv_per_driver`,
  `test_container_launch_keeps_prompt_off_cmdline`.

**Counting agent processes with `pgrep -f` over-counts.**
- To detect orphaned rounds, count per container the processes whose argv starts with the
  agent CLI (`codex exec` / `claude --model`); exactly one per running round is expected.
  Read `/proc/<pid>/cmdline`; `pgrep -f` also matches the outer `bash -lc`, whose command
  line contains the same string.

**claude round logs were empty when the round was killed.**
- Cause: the default `text` output prints only when the turn ends, and rounds routinely end
  by being killed at the cap.
- Handled by: the claude driver always uses `--output-format stream-json --verbose` (NDJSON,
  one event per line as it happens). `budget.classify()` must judge claude rounds from the
  last `type=result` event (`is_error` / `subtype`), because the old "API keyword and text
  < 2000 bytes" heuristic never matches NDJSON; the split is `budget.is_stream_json()`.
  **Change the output format and the classifier together.**
- Known asymmetry: codex transcripts are plain text and usually far over 2000 bytes, so codex
  API failures are caught only when the CLI exits non-zero.

**Grepping a codex round log for a return code or an error string gives false positives.**
The codex driver echoes the whole prompt into its log, so everything the prompt and the
skills *document* is also in there as plain text. Observed while monitoring a live batch:
`grep -c "rc=4"` over the round logs reported quota rejections in two runs and `rc=6`
selftest failures in six -- every single hit was the prompt's own sentence explaining what
those codes mean, plus the return-code table in `hiker-framework`. There had been no
rejection of either kind. Match the **message** a real failure prints, not the code:
`submission quota exhausted (N evaluated + M in flight / limit L)` from `submit/quota.py`,
or `pre-submit selftest did not pass` from `cli/main.py`. Better still, read the ledger:
a rejected submission leaves no row at all. The same trap applies to any phrase the prompt
quotes -- "converged", "idle", "apifail" are all in the prompts too.

**Timeout reaping kills two process levels.** `_kill()` kills the outer bash and its
direct children (the CLI); grandchildren (long tool commands) are not targeted explicitly.
If the round log carries the "could not confirm killed" warning, check the container by hand.

**agy takes `-p -` as the literal prompt `-`.** Unlike codex, the Antigravity CLI has no
"read the prompt from stdin as text" mode: `-p` is a value flag, a bare `-p` prints help and
exits 2, and `-p -` happily runs a turn whose entire user message is the string `-`. That
round costs tokens, exits 0, changes nothing, and is scored IDLE -- it looks exactly like an
agent that decided there was nothing to do. The only stdin path is
`--input-format stream-json`, one NDJSON message per line, and the message key is `event`
(claude's `type` is rejected). `AgyDriver` uses it; do not "simplify" it back to `-p`.

**A new NDJSON CLI needs its own branch in `budget.classify()`.** agy's events are keyed
`event`, not `type`, so `is_stream_json()` does not see them; without `is_agy_stream_json()`
every agy log would fall into the plain-text heuristic, which requires the whole text to be
< 2000 bytes, and so **every failed agy round would be scored ok/idle** -- no backoff, no
effort downgrade, no circuit breaker. agy also exits 0 when a headless turn ends `WAITING`
on a permission prompt, so the exit code alone is not enough either; the classifier requires
`status == "SUCCESS"` in the final `event=result`.

## 2. Docker and bind mounts

**Container-to-host bind-mount visibility lags by about 200 ms.** Do not read a file on the
host right after the container wrote it; the round sentinel exists partly for this (once the
sentinel is visible, everything before it is too).

**A single-file bind mount turns into a dead inode** once the host replaces the source file
(rename / recreate). Mount directories instead; the GPU socket is mounted as a directory for
this reason. The run-level `state.json` is a single-file read-only overlay, so the container
may see a stale copy; agents do not need it.

**Renaming over a single-file bind-mount source fails with `EBUSY` on some filesystems.**
- Symptom: right after the seed evaluation, the first `state.json` write raises
  `[Errno 16] Device or resource busy` and the task ends with `launcher error` before any
  agent round (seen on a Lustre filesystem; ext4 is fine).
- Cause: a file bind nested inside a directory bind, with `os.replace(tmp, state.json)` on
  the host.
- Handled by: `util.write_json` falls back to overwriting in place on `EBUSY` only (keeps the
  inode; non-atomic, but writers hold `file_lock` and `read_json` returns the default on a
  half-written file); `tests/test_util.py::test_write_json_falls_back_in_place_on_ebusy`,
  `test_write_json_other_oserror_still_raises`.

**`/tmp` is not shared** between the host, the agent container and exec containers. Put
anything that crosses the boundary under the run directory.

**`-v` silently creates a missing source directory; `--mount` fails.** Read-only overlays
use `--mount` so a missing source fails closed; that is why the launcher runs
`prepare_task` (and `prepare_readonly()`) before creating the container. Do not reorder.

**A stuck docker CLI turned a ticket into `status=error`.**
- Symptom: under heavy load, a submission was charged but got no score; `broker.log` showed
  `broker error` with two chained exceptions.
- Cause: `docker start` hit its timeout, then the cleanup `docker rm -f` timed out too and
  masked the first exception.
- Handled by: `runner._docker()` never raises; timeouts and `OSError` become a sentinel
  return code (`_DOCKER_STUCK`): stuck `docker start` -> rc=127, `docker wait` reaching the
  timeout -> rc=124 with `timed_out=True` (keep that distinction);
  `tests/test_gpu_docker_resilience.py`.

**Host-side `pkill -f <broad pattern>` can kill your own shell** (your command line contains
the pattern). Check with `ps aux | grep` first.

**A hand-started debug container cannot submit.** `bash infra/container.sh <run-id> create`
has no launcher, so nobody drains the outbox: `hiker submit` returns rc=7 and selftest rows
pile up in `outbox/selftest/`. Expected; use `hiker run` for real work.

## 3. GPU sharing and evaluation reliability

**Shared GPUs make workloads fail silently.** When another job fills GPU memory, large
workloads fail and score 0 while the evaluator still prints a pass count. Keep
`eval: {abab: true}` on (the `hiker new` template has it; the code default is off) and read
`detail.csv` for non-`PASSED` rows.

**Lease timeouts used to crash instead of returning an rc.**
- Symptom (old code): socket requests answered rc=125, official tickets ended
  `status=error`, and a seed evaluation that waited too long aborted the whole run.
- Cause: `lease()` is a context manager and raises `TimeoutError` **when entering the
  `with`**; the `except` sat before the `with` and never fired.
- Handled by: both `client.gpu_run()` and the daemon wrap
  `ExitStack.enter_context(lease(...))`; a lease timeout is rc=124 with `gpu=None`,
  `timed_out=False` and the message `timed out waiting for a GPU lease ...` in `error`
  (`broker.log` and `launcher.log` print it as `error=`); `tests/test_gpu_lease_timeout.py`.
- Still open: the ticket gets an `eval_status=error` row (no score) and is charged; a seed
  row like that is not re-evaluated on rerun.

**`rc=126` from selftest while official scores look fine.**
- Symptom: every agent selftest returns "evaluator produced no output (rc=126)", while
  `summary.tsv`, `submissions.csv` and seed scores are normal; agents work blind.
- Cause (historical): the benchmark root was hard-coded twice in `runner.py` and did not
  follow the benchmark's move into the `bench_repo/` submodule, so the evaluator's
  `extra_mount` was rejected as out of bounds.
- Handled by: a single `runner.bench_src()` following `util.bench_repo()`;
  `tests/test_gpu_mounts.py`. If you set `HIKER_BENCH_REPO`, give `hiker-gpud` the same value.
  To look for this class of problem, grep `runs/*/tasks/*/evals/` for
  `not under an allowed root` / `not under this task directory`.

**`hiker gpu-run` argument traps.**
- No `--` before the command: `cmd` is `argparse.REMAINDER`, so `--` is passed through and
  fails as `--: command not found` (rc=127). A `--` belonging to the command
  (`run-iket ... -- python k.py`) is fine.
- `-o` must be an absolute path: a relative one is resolved against the daemon's cwd and
  rejected (rc=126). Without `-o` the output is not collected at all.

**Selftests can starve.** GPU leasing is unordered polling with no priority; when official
evaluations saturate the GPUs, selftests wait. The lease directory is machine-wide, so other
users' daemons compete for the same GPUs. A long wait in gpu-run is queueing, not a hang;
check the lease files.

**nvidia-smi shows no processes on a busy GPU.** When the EvoKernel host is itself a container
talking to the real host's dockerd, exec containers are sibling PID namespaces and the driver
omits their processes. Judge occupancy by memory and utilization; see who runs where in
`daemon.log` and the lease files. `NOT_OCCUPIED` then relies on the memory criterion only.

## 4. Images and toolchains

**A mutable `latest` tag was silently replaced** by an outside build with another CuTe DSL
version and without the Triton patch; selftests and official evaluations ran on it. Tags are
now derived from measured versions and `infra/build.sh` refuses to overwrite a tag with
different content (`FORCE=1` backs up first). Never point defaults at `latest`.

**Triton fails at first launch with `FileNotFoundError: launch.h not found`.**
- Cause: the benchmark's pinned fbtriton wheel installs `launch.h` under `runtime/`, while the
  driver looks under `backends/nvidia/`. Every `@triton.jit` kernel and `torch.compile` fails;
  build and import without a GPU look fine.
- Handled by: `infra/Dockerfile` step 4b copies the header only; it does **not** change the
  Triton version (that would diverge from the official stack).

**TileLang is pinned to 0.1.11 and installed with `--no-deps`.**
- Newer releases require an `apache-tvm-ffi` version that conflicts with the one sol_execbench
  pins, and some pull in a plain Triton that overwrites fbtriton in the same directory,
  silently changing the evaluation stack. Step 4c asserts the tvm_ffi pin and the fb Triton
  at build time.
- TileLang is not in SOL-ExecBench's `SupportedLanguages`: declare `languages: ["pytorch"]`
  and list `tilelang` under `dependencies`. Such solutions work locally but cannot be
  submitted to the official leaderboard.
- `T.Kernel`'s first dimension is `gridDim.x`. Putting a large row count in the second
  dimension exceeds the `gridDim.y` limit of 65535 and fails with
  `CUDA_ERROR_INVALID_VALUE` **only on the largest workloads**.
- `tilelang.lower()` does not accept a plain `"cuda -arch=sm_XY"` string target; pass a dict
  or a `tvm.target.Target` built from one, and wrap kernels using `T.gemm` in
  `with target:` (otherwise `Target context required`).
- Default `T.gemm` lowers to `mma.sync` + TMA + `setmaxnreg` warp specialization, not tcgen05
  (that needs `T.tcgen05_gemm`).
- Lowered sources include TileLang's bundled CUTLASS/CuTe headers; without an explicit `-I` to
  the bundled copy, the image's default include path may pick up a different CUTLASS version.

**CuTe DSL differs between the two images.** The agent image has 4.6.3 (IKET ships only from
4.6), the eval image 4.4.2 (the official stack). Code that runs under `gpu-run` may use APIs
missing in 4.4.2; the mandatory submit pre-check catches it (rc=6, not queued, not charged).
When installing CuTe DSL 4.6 with `--no-deps`, its extra dependencies
(`nvidia-cutlass-dsl-libs-core`, `protobuf`, `nvidia-cuda-nvdisasm`) must be added by hand;
without `protobuf`, `run-iket` fails with `ModuleNotFoundError: google`. The Dockerfile runs
`run-iket --help` so this fails at build time.

**Arch-specific instructions need an `a` target.** tcgen05 / TMEM / `setmaxnreg` fail in ptxas
with "not supported on .target 'sm_XY'" unless compiled for `sm_XYa`. With nvcc 13.x,
`-arch=sm_XYa` still emits a generic `compute_XY` PTX and fails; use
`-gencode=arch=compute_XYa,code=sm_XYa`. When a solution passes **no** `-gencode` / `-arch`,
SOL-ExecBench injects flags per `target_hardware` (`_inject_gencode_flags` in
`driver/problem_packager.py`). The seed declares only `LOCAL`, which targets the local SM
without the `a` suffix. For architecture-specific instructions, pass the appropriate
`-gencode` flag explicitly. Passing any arch flag disables automatic injection.

**IKET.**
- The postprocess option is `--postprocess perfetto` (not `pftrace`, which is rejected with
  `invalid choice`); avoid `all`, which also writes a huge `.trace.json`.
- The output JSON schema has been observed to differ from the skill's documentation (indexes
  into top-level string / location tables instead of inline names); check the actual file.

**ncu needs `SYS_ADMIN`.** Without it ncu fails with `ERR_NVGPUCTRPERM`. `gpu-run` dev commands
get root + `SYS_ADMIN` (`runner._purpose_args()`); evaluations never do.

**SPEC.md once hard-coded the wrong GPU.** The hardware line is now measured at
`prepare_task` time (`provider.detect_gpu()`, "unknown" rather than a guess); SPEC.md and the
manifest are rewritten on every `hiker run`. Tests must monkeypatch `detect_gpu`.

## 5. Profiling artifacts and disk

**Every codex run re-downloads a ~205MB plugin catalogue.** On startup the codex CLI
clones its plugin marketplace into `$CODEX_HOME/.tmp/plugins/` -- a git checkout of a few
hundred third-party plugin definitions (adobe, airtable, canva, circleci, ...), ~27MB of
pack plus the working tree. Because each run gets a private `.agent-home/codex`, this is
fetched again per run: measured at 204-205MB in all four codex runs of one batch, while
the claude-driven runs of the same batch were at 6.8MB total. It dominates the on-disk
size of a codex run (the actual task directory was 3.6MB), and it is a network fetch
before the first round.

Nothing installs or loads these, and across a batch no agent ever referenced the
catalogue, so it is overhead rather than a confound -- but note the asymmetry it implies:
a codex agent *can* install a plugin mid-run, while claude and agy agents get read-only
skill mounts and cannot. If a run's tool surface has to be pinned, that is the gap to
close. Budget for it when sizing disk: ~210MB per codex run, flat, plus log growth.

**Profiler outputs entered submission snapshots.**
- Symptom: hundreds of MB per commit (traces, perfetto files), stored once in git and
  extracted again for every evaluation.
- Cause: `hiker submit` does `git add -A` and the broker evaluates `git archive` of the whole
  tree.
- Handled by: `vcs.ensure_gitignore()` (called by `init_repo()`) writes the
  `vcs.DEFAULT_GITIGNORE` rules (`iket_out*/`, `*.pftrace`, `*.trace.json`, `*.ncu-rep`,
  `*.nsys-rep`, `__pycache__/`, ...) to **both** the workspace `.gitignore` and
  `.git/info/exclude` (idempotent via `EXCLUDE_MARKER`). Both are required: agents "cleaning
  the workspace" have deleted the untracked `.gitignore`. Hot-fix a running run with
  `vcs.ensure_gitignore(<submit dir>)`. Tests:
  `tests/test_vcs.py::test_commit_all_skips_profiling_artifacts`,
  `test_exclude_survives_agent_deleting_gitignore`. Linked git worktrees share the main
  repo's `info/exclude`, so the rules hold there too.

**Profiler outputs fill the disk.**
- Agents also write outputs outside `submit/` (the task directory, `plan_bestof_merge`
  worktrees under `tasks/<task>/worktrees/`), where ignore rules do not matter but disk does.
  A single IKET run with `--postprocess all` produced several GB; the raw capture
  `<out>/iket/pid_*/iket.data.json` alone can exceed 10 GB and is invisible to `ls` (only
  `du` shows it). With many concurrent runs this is the one resource that can kill every
  experiment at once.
- Monitor: `find runs -name 'iket_out*' -type d -exec du -sh {} +` and `df -h`.
- Clean up: delete the `iket/` subtree of a finished output directory, `.trace.json`
  (derived from the perfetto trace) and `.pftrace` when a `.pftrace.gz` exists; keep the
  `.gz` and the HTML viewer (`gunzip -k` restores). First make sure the conclusions are in
  STATE.md and that no current round is using the files (check mtime/atime).
- Prompts should ask for `--postprocess perfetto` and a single representative workload.
- When checking whether artifacts slipped into snapshots, include worktrees:
  `for s in runs/*/tasks/*/submit runs/*/tasks/*/worktrees/*/; do git -C "$s" add -An; done`.

## 6. Host setup

**Non-root host.** The base image's default user follows whoever built it, and the run
directory is shared between container and host, so the uids must match. `infra/Dockerfile`
installs as root and switches to `RUNTIME_UID/GID` at the end (`build.sh` passes
`$(id -u)/$(id -g)`), keeping `HOME=/root` because the CLI homes are mounted there.

**Proxy-only internet.**
- Build: `build.sh` passes `HTTP(S)_PROXY` as build args and adds `--network host` (build-time
  only).
- Agent containers stay on the bridge network (host networking would expose every loopback
  service). Forward the proxy onto the docker bridge and let the launcher inject it:
  `socat TCP-LISTEN:<port>,bind=<docker0-ip>,reuseaddr,fork TCP:127.0.0.1:<port>` plus
  `HIKER_AGENT_PROXY=http://<docker0-ip>:<port>` (`container.build_run_argv(proxy=...)`;
  unset = unchanged behavior).
- Some API relays reject non-standard clients, so a bare `curl` can fail where the CLI works;
  test connectivity with `claude -p` inside the container.

**Compile-cache root.** Exec containers use a private cache (`runner.CONTAINER_CACHE`,
destroyed with the container), so the docker backend needs nothing on the host. Only the
`direct` backend reads `SOLEXECBENCH_CACHE_PATH`; on a non-root host point it at a writable
directory such as `$HOME/.cache/sol_execbench`.

**Small root disk.**
- If docker is installed by hand, set `/etc/docker/daemon.json` with a `data-root` on the big
  disk, `"storage-driver": "overlay2"` and `"features": {"containerd-snapshotter": false}`.
  Recent docker versions default to the containerd image store, which puts images under
  `/var/lib/containerd` regardless of `data-root`. Configure the NVIDIA runtime with
  `nvidia-ctk runtime configure --runtime=docker`. The base image alone is tens of GB.
- Put Hugging Face and pip caches on the big disk too (`HF_HOME`, `PIP_CACHE_DIR`) before
  downloading the benchmark data (several GB).

**The base image needs BuildKit.** The benchmark's `docker/Dockerfile` uses
`RUN --mount=type=cache`, which the classic builder rejects ("the --mount option requires
BuildKit"). `build.sh` therefore builds the base image with `DOCKER_BUILDKIT=1` (install the
docker buildx plugin) and keeps the classic builder only for the two EvoKernel images, whose
per-layer output makes failures easier to locate.

**`download_data.sh` can fail and still exit 0** (no `set -e`). Check
`ls bench_repo/data/benchmark` afterwards.

## 7. GPU clocks

**Clock locks disappear silently.** The benchmark authors measured the baselines on SM100 GPUs
with clocks locked at 1500 MHz. A reboot or driver reload can clear the lock and affect scores.
EvoKernel sets `lock_clocks: false` for evaluations. The evaluation image's entrypoint lacks
permission to change the host's clock settings and may print `Clock locking failed`.
Development containers skip that entrypoint. To match the benchmark clock setting, run
`nvidia-smi -lgc 1500,1500` on the host. Check the lock each monitoring cycle with
`bash tools/check_clocks.sh`. Memory clock controls depend on the device and driver.
- `-lgc` pins both limits, so an **idle** GPU below target means the lock is gone: `--fix`
  re-locks, `--fix --allow-reset` resets idle GPUs whose re-lock fails.
- A **busy** GPU below target is only reported: some workloads pull the clock down, and
  leases are exclusive, so evaluations never share a GPU with that workload.

**A broken GPU that cannot be reset.** Symptom: no processes, 100% utilization, low clock,
`-lgc` returns success but nothing changes. `--gpu-reset` fails with "In use by another
client" when `nvidia-fabricmanager` holds every GPU (NVSwitch systems), and stopping it would
cut NVSwitch traffic for every running experiment. Fence the GPU instead:
`python tools/hold_gpu.py <index> --relock` holds its lease file, `lease()` skips GPUs it
cannot lock, so the GPU leaves the pool without restarting `hiker-gpud` or editing run.yaml;
the tool releases the lease once the GPU is idle at the target clock for several checks.
Judge brokenness only while the GPU should be idle.

## 8. Scoring and ledger traps

**`summary.tsv` exists for an interrupted run too, with an empty verdict.** The signal
handler's `emergency_cleanup()` calls `ledger.merge_run_ledger()` on the way out
(`launcher.py`), and that builds every row from `meta.get("verdict", "")` -- so a run
killed before its task reached the gate still gets a complete-looking scorecard: one row
per task, `attempts: 0`, and every score column blank.

So **"summary.tsv exists" does not mean "this run produced a result"**, and anything built
on top of EvoKernel that uses it as a completion test will go wrong in both directions: a batch
runner skips the interrupted run forever (never retried, absent from the results, with
nothing saying so), and an aggregator reports it as a finished run with a blank score,
quietly deflating whatever mean it feeds. Both were observed while driving a 53-run batch.
Test for a verdict on every row instead:

```python
rows = list(csv.DictReader(open(run / "summary.tsv", newline="")))
finished = bool(rows) and all((r.get("verdict") or "").strip() for r in rows)
```

`meta.json` is the better source anyway when you want per-task state: `verdict` plus
`exit_reason` and `wall_secs`, which you need regardless (see the `converged`-at-the-tail
note in [Flow behaviors](#9-flow-behaviors)).

**The same commit scores differently twice.** Two official evaluations of one commit have
differed by roughly 10% to 34%. A/B/A/B only guards drift within one pair, not machine load
between evaluations. `ledger.best_row()` takes the historical maximum, so resubmitting alone
can raise BEST, and the broker neither deduplicates nor caches (it charges again). When a
score jumps, check the `commit` column first.

**`ab_unstable`: empty is not zero.** The `ab_unstable` column of `submissions.csv` counts workloads still
unstable after A/B/A/B retests (`broker.ab_unstable()`); empty = no signal (abab off),
`0` = measured and stable. Non-zero means persistent jitter, possibly from contention. The row can still become BEST. `result.json` of that evaluation has
`unstable_after_retest` and the GPU memory in use.

**Re-evaluations used to overwrite each other.** A second evaluation of the same commit now
writes `evals/<commit12>-<ticket>/` instead of `evals/<commit12>/` (`broker.eval_out_dir()`;
`tests/test_broker_eval_dir.py`), so each ledger row's `detail_csv` is its own.

**`per_workload_timeout` limits the whole evaluation.** Despite the name, it is the value
passed to `sol-execbench --timeout`, which bounds the entire evaluator subprocess including
reference timing. A task whose torch reference is slow scores 0 on every workload in a full
evaluation while quick selftests (no reference timing) pass. Raise
`eval.per_workload_timeout` (keep `eval_timeout` above twice the value; an abab pair is two
passes) or use `eval.bb: true` (no live reference). Look for the evaluator's timeout message
in `evals/*/eval*.log`.

**Workloads whose `axes` are identical.** Some tasks distinguish workloads only by inputs, so
strict alignment by `axes` matched many rows and the seed evaluation crashed. `workloads.py`
`resolve_lines()` falls back to position only when the jsonl and table row counts match and
the positional row is among the matches; `match_trace()` matches traces by the
`workload.uuid` the evaluator echoes back. Zero hits or count mismatches still fail.
Tests: `tests/test_workloads.py` (`test_resolve_lines_*`, `test_match_trace_prefers_uuid_then_axes`),
`tests/test_scoring.py::test_score_aligns_ambiguous_axes_by_uuid`.

**Tolerance key typos are silently ignored upstream.** SOL-ExecBench's pydantic model drops
unknown keys, so `required_match_ratio` (instead of `required_matched_ratio`) grades with the
default. `hiker op check` rejects unknown keys for custom ops.

**Local `sol_score` is uncapped.** A workload faster than SOL scores above 1 locally; the
leaderboard clamps to 1.0. Clamp before comparing.

**Quick and full scores are not comparable.** Quick selftests use fewer iterations and skip
reference timing; the `mode` column of `selftest.csv` records which. Pre-submit checks are in
`selftest.csv` too, with `msg` starting `submit precheck:`.

**Custom ops may use the `speedup` metric.** Without SOL times for every workload the metric
is `speedup` (1.0 = on par), and `gate.eps` is then in speedup units. Never compare
`score_mean` across tasks with different metrics.

**`infra_failures` counts only API failures.** In `flow_result.json`, both the top level and
`per_agent` count only APIFAIL; rounds killed at the cap are `rounds_timeout`. (An older
version counted timeouts in `per_agent.infra_failures`, pointing at "unreliable model" when
the truth was "rounds too short".) Tests:
`tests/test_flow_base.py::test_timeout_is_not_counted_as_infra_failure`,
`test_per_agent_counters_sum_to_top_level`.

**A workspace whose deliverable is not `kernel.py` was reset to the seed.** When agents
delete `kernel.py` (e.g. the deliverable became a `.cu` file), restarting or forking the run
used to rewrite the seed `kernel.py` and reset `solution.json` to `pytorch` (HEAD unchanged;
visible only in `git status`). Now `provider.materialize` writes the starting point only when
**both** `kernel.py` and `solution.json` are missing;
`tests/test_provider.py::test_materialize_keeps_non_python_deliverable`.

## 9. Flow behaviors

**Effort downgrades used to be permanent.** On APIFAIL with `fail_streak >= 2` the effort steps
down `max -> high -> medium -> low`; one short gateway outage then left the rest of the task
at low effort, with only an `effort downgraded` line in `flow.log`. Now the first OK or IDLE
round restores `Agent.base_effort` and logs `agent=<name> recovered, effort restored to
configured value ...`; TIMEOUT does not reset `fail_streak` and does not restore.
`tests/test_flow_base.py::test_effort_restored_after_recovery`.

**Short outages end tasks.** `max_infra_streak` defaults to 5 consecutive failures (APIFAIL
and TIMEOUT share `fail_streak`); a gateway outage of a few minutes ends tasks as
`infra_failure`. Long runs should set `max_infra_streak: 30` (the default of `*/critic` and
`goal_cuda`).

**The default round cap is a time limit.** Two full-length serial rounds can
consume the task budget. Shorter rounds can run many more times. Set `max_round_secs`
to give a relay enough turns. Check the rendered `ROUND_HUMAN` value against
the real limit in `flow.log`. See [round length](flow_abstraction.md#21-round-length-always-use-selfround_timeouttask).

**`converged` at the budget tail is often spurious.** Convergence = `max_idle` consecutive
rounds with no change under `submit/`, but `state/` is outside `submit/`. Near the deadline
agents often only update notes; each round takes seconds, is IDLE, and the loop starts
another as long as more than `min_round_secs` remain, so the task "converges" a few minutes
before the budget ends. Read `exit_reason=converged` against `wall_secs` and the budget.
In staged flows (`ralph_loop_variants/*-script`) the same happens before every stage
deadline and can end a whole task in stage 1; use `min_round_secs: 1800`, `max_idle: 8` and
`idle_advances: true` (idle rounds advance the stage instead of ending the task). Whether to
change the convergence rule is an open policy question.

**Work outside `submit/` counts as idle.** `tree_fingerprint` hashes only `submit/` file
contents; agents that work elsewhere look idle.

**Silent configuration fallbacks.** Flow `cfg` has no schema: a misspelled parameter
(`max_turn`) silently uses the default. `fix_across_workloads` and `predict_then_calibrate` look agents up by the names
`large_model` / `small_model`; a misspelled name silently falls back to "last / first agent"
(visible only in `per_agent`). A second `Flow` subclass in one `flow.py` is silently ignored.

**Instructions in the middle of SPEC.md are often ignored**, and SPEC.md is rewritten on every
`hiker run` anyway. Strategy belongs in the round prompt.

**Editing in-repo prompts affects running runs** (templates are re-read every round). Use a
per-run copy via `flow.dir`.

## 10. claude `/goal` mode

**`/goal <text>` has a 4000-character limit on the goal condition, and the whole piped
prompt counts against it -- not just the first line.** Observed destroying an entire
8-hour budget across three runs simultaneously (all three models of a comparison batch):
every single round of all three `goal_cuda` runs failed identically, from round 1 to the
last, each in ~50ms with `result="Goal condition is limited to 4000 characters (got
5340)"`. `budget.classify()` saw `is_error=False, subtype=success` (claude reports this as
a normal turn, not an API error) and `changed=False`, so every round was correctly scored
IDLE -- but `goal_cuda` has **no convergence check** (`/goal` is supposed to mean "don't
stop until done"), so the flow kept retrying the same oversized prompt for the entire
budget: ~26,000 rounds, zero tokens spent, zero real work, score frozen at the seed.
- Symptom: a `/goal`-driven round log shows `"model":"<synthetic>"`,
  `"num_turns":0`, `"total_cost_usd":0`, and a `result` field containing `Goal condition
  is limited to 4000 characters`. `exit_reason=budget_exhausted` with a seed-level score
  and a submission count of 1 (the seed) looks identical to "the agent never did
  anything" from the outside -- check the round log content, not just the verdict.
- Cause: Claude Code's `/goal` command treats the **entire** `-p` prompt text as the goal
  condition when it is piped via stdin (as every round here is, to keep the prompt off
  the process command line) -- there is no delimiter that ends the goal and starts plain
  instructions. A flow that renders a long round template with `/goal ...` on the first
  line silently exceeds the limit the moment the template itself (plus path/state
  substitutions) is near or over ~4000 characters.
- What to do: keep a `/goal`-flow's round template well under 4000 characters **after**
  substitution (measure with realistic path lengths, not just the raw template file size
  -- paths alone can add 500+ characters when repeated several times). Push mechanics
  that are already documented elsewhere (selftest/submit commands, GPU access, profiling,
  skill lookup) out of the template and rely on `SPEC.md` / the `hiker-framework` skill
  instead, the same way the flows that don't mention skills already rely on SPEC.md for
  everything else. Leave real margin (not just under 4000): `{{SUBMIT_STATUS}}` and path
  placeholders vary by run directory name and ledger history.

**The `/goal` Stop-hook evaluator can be rejected by an API relay, and then lets the agent
stop.**
- Symptom: a `/goal`-driven flow (`goal_cuda`) behaves like a loop without any convergence
  judgment: the agent stops whenever it wants. The session transcript contains
  `Hook evaluator API error`.
- Cause: some Anthropic-protocol relays reject the evaluator request (e.g. HTTP 403 "use the
  standard client"), independent of which model it is routed to. An evaluator failure is a
  non-blocking hook error, which **allows** the stop.
- What to do: check transcripts for that string before trusting a `/goal` run. A workaround
  (not in this repo): pass `claude --settings <json>` with a deterministic `command` Stop hook
  that returns `{"decision": "block"}` until a deadline stored in the read-only `task/`
  directory, without any API call, and resume the same session with `--resume <session-id>`
  when the process exits early.

## 11. Ascend 910C

**910C is two dies per NPU, numbered in table order.** `npu-smi info` (25.5.0) prints a head
row `<npu> <name>` and a body row `<chip> <phy-id> | bus-id | ...` for each die; the logical
device index is the `Phy-ID` (0..15 for 8 NPUs), not the physical NPU number. The process
table below is keyed on `(NPU, Chip)` and its rows look like die rows, so the parser splits
at the `Process id` header (`AscendBackend._parse_rows`). 910B3 prints one die per NPU with
only a chip column; both layouts are covered in `tests/test_accel.py`.

**An idle 910C die still holds ~3 GiB.** The driver keeps a baseline allocation, which is
above `CardInfo`'s default 1024 MiB threshold, so `NOT_OCCUPIED` filters out even free dies;
use the default `LEAST_OCCUPIED` policy on 910C.

**Exposing a die needs `--group-add`.** Under `--runtime ascend`, `--device /dev/davinci<N>`
alone is not enough for a non-root container user: the device node's gid must be granted
(`--group-add <gid>` from `os.stat(node).st_gid`), and only management nodes that exist on
the host (`/dev/davinci_manager`, `/dev/devmm_svm`, `/dev/hisi_hdc`) are mounted. The runtime
does not renumber the visible die to `0`, so the container gets the **host** index via
`-e ASCEND_VISIBLE_DEVICES=<index>` (`container_env()` returns `{}`).

**The `ascend` dockerd rejects `--cap-add SYS_ADMIN`.** Dev exec containers use the backend's
`dev_caps`, which is `()` on Ascend; they remain root and profiling works without the cap.
The host dockerd's default runtime is also `ascend`, so the GPU-less agent workspace
container must run with `--runtime runc` (`AscendBackend.agent_runtime`), otherwise it fails
to start.
