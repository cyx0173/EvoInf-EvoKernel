# Submission and GPU queueing: two independent paths

An agent has only two actions that "cost" something: **submitting for official
evaluation** (quota-limited, authoritative) and **borrowing a GPU to run a
command** (free, non-authoritative). The two are implemented separately, and
even their transports differ on purpose:

| | Submission (submit) | GPU borrowing (selftest / submit pre-check / gpu-run) |
|---|---|---|
| Transport | **file queue** `tasks/<task>/queue/` | **unix socket** `/var/run/hiker/gpu.sock` |
| Consumer | `Broker` thread (inside the launcher, `submit/broker.py`) | the long-running `hiker-gpud` daemon (`gpu_runner/daemon.py`) |
| Queue structure | `pending/` ordered by mtime, first come first evaluated | one flock file per GPU, **polled; unordered competition** |
| Unit | a git commit (the snapshot is evaluated) | one command (a short-lived exec container, destroyed afterwards) |
| Bookkeeping | `ledger/submissions.csv` (authoritative) | `ledger/selftest.csv` (reference only) |

Why submission uses files rather than the socket: submissions are rare, need no
streaming output, and **each request file is itself an audit record** (see the
header of `submit/queue.py` and [`../DESIGN.md`](../DESIGN.md)). Why GPU
borrowing uses a socket: it needs a liveness signal - "the GPU is returned the
moment the caller is killed" - and a lease is released automatically when its
file descriptor closes.

The rest of this document walks through each path, then lists every
configuration item. How flows call these interfaces is in
[`flow_abstraction.md`](flow_abstraction.md); the meaning of every rc is in
[`return_code.md`](return_code.md).

## 1. Submission path: agent -> file queue -> broker -> ledger

### 1.0 Read-only ledgers, outbox delegation

Inside the agent container, each task's `tasks/<task>/ledger/`, `queue/` and
`task/` (statement + manifest) and the run-level `ledger/` and `state.json`
are **read-only**: a `--mount type=bind,readonly` overlay sits on top of the
writable run-directory mount (`infra/container.py:protected_paths`). Exec
containers (started by gpud; `dev` ones run as root + SYS_ADMIN) get the same
read-only overlays for `ledger/ queue/ task/ outbox/`
(`runner.readonly_overlays`); even as root, `mount -o remount,rw` is denied
(by AppArmor). Without this, an agent could drop a JSON file into
`queue/pending/` to bypass the quota and interval, and could edit
`submissions.csv` or the manifest's `submit_policy`.

So the CLI inside the container cannot write the ledgers, and two operations
are delegated to the host (`submit/outbox.py`):

| In the container | Posted to | Host broker thread (`ingest_all()` every poll cycle) |
|---|---|---|
| `selftest` (including the submit pre-check) | `outbox/selftest/<id>.json` = one selftest.csv row | appended as-is to `ledger/selftest.csv` |
| `submit` (step 4) | `outbox/submit/<id>.json` = commit / msg / agent / precheck | under the `queue/.quota` lock, **re-checks quota and interval**, verifies the commit really exists in the submit repo -> enqueues and writes `outbox/reply/<id>.json` |

- The route is chosen by `outbox.is_direct()`: if `ledger/` is writable (host /
  unit tests / manual debugging) the CLI writes directly; if not (inside the
  container) it uses the outbox. **No environment variable is involved** - an
  agent cannot change its mounts but can change its environment.
- The host only takes allow-listed fields and computes `task_id` / `ticket` /
  `enqueued_at` / `commit_ts` itself; `commit` must be a 40-character sha (the
  host does not resolve ref names on the agent's behalf).
- The host claims a request with `os.rename(.json -> .claimed)`; a client that
  waited `OUTBOX_REPLY_TIMEOUT` (120 s) withdraws it with `unlink`. Only one of
  the two can succeed on a given file, so **rc=7 with "withdrawn" means
  definitely not queued**; if the host had already claimed it but no reply
  arrived, the client reports that the outcome is unknown.
- The outbox is writable by the agent, so it **can forge selftest rows and
  pre-check summaries**. The former are non-authoritative anyway; the latter at
  most lets the agent waste its own quota on a commit that will not run.
  Quota and interval cannot be forged.
- Selftest rows are recorded **asynchronously**: after `hiker selftest`
  returns inside the container it takes one poll cycle (<= 3 s) for the row to
  appear in `selftest.csv`. When the launcher is not running (a hand-started
  debug container), the outbox only fills up and `submit` returns rc=7.
- The source of a read-only mount must exist when `docker run` happens, so the
  launcher **runs `prepare_task` before creating the container**, and
  `create()` calls `prepare_readonly()` to pre-create the three queue states,
  `ledger/`, the three `outbox/` subdirectories and an empty `state.json`. Task
  directories added mid-run would not be protected (EvoKernel creates them before launch).
  `state.json` is a single-file bind: after the host replaces it with
  `os.replace`, the container still sees the old inode (see
  [`pitfalls.md`](pitfalls.md)); agents do not need to read it.

### 1.1 Agent side: `hiker submit` (`cmd_submit` in `cli/main.py`)

Four steps. The commit and the enqueue happen inside a critical section under
the `queue/.quota` file lock (inside the container `queue/` is read-only, so
the commit lock falls back to `outbox/submit/.quota`, and the enqueue is done
by the host under `queue/.quota`, see section 1.0). The lock is on the ledger,
not on the workspace, so the "two `live_weave` agents never coordinate"
semantics are unaffected. The pre-check selftest takes minutes of GPU time and
is **deliberately outside the lock**; otherwise another agent's submit on the
same task would be blocked behind it:

1. **Quota check** (`submit/quota.py:check`, the same code the host uses on
   intake):
   - evaluated submissions (non-seed rows in submissions.csv) + in-flight
     submissions (pending + running) >= `max_submissions` -> reject, rc=4;
   - less than `min_interval_seconds` since the last submission (latest
     timestamp in the ledger and the pending queue) -> reject, rc=4.
   - Parameters come from the `submit_policy` section of `task/manifest.json`
     (materialized from `run.yaml` `submit:`; defaults 50 submissions / 120 s).
     **In-flight submissions count against the quota** - queued submissions are
     not free.
   - Checked three times in total: once without the lock (so step 3 does not
     waste a GPU when the quota is already used up), once under the lock before
     committing, and once under the lock before enqueueing (in case another
     agent on the same task used the quota during step 3). Inside the container
     the first two are only "early rejects"; the third is done by the host and
     is authoritative.
2. **`vcs.commit_all()`**: `git add -A` of the whole workspace + commit
   (profiling artifacts are blocked by `.git/info/exclude`, see
   [`pitfalls.md`](pitfalls.md)). A failed commit returns rc=5.
3. **Pre-check selftest (`_precheck`, mandatory, cannot be skipped)**: using
   the broker's own `checkout_snapshot()`, the new commit is exported to
   `tasks/<task>/evals/.presnap-<c12>-<pid>/`, a selftest runs on the
   **snapshot** (default quick = first 25%; `--precheck full` runs everything;
   limit `--precheck-timeout`, default 1800 s), and the snapshot is deleted
   afterwards. It goes through the same path as `hiker selftest` (evaluator ->
   gpud -> **eval image**), and its result is recorded in `ledger/selftest.csv`
   as usual (`commit` = that commit, `msg` starting with `submit precheck:`).
   `status != ok`, `n_total == 0`, or any failed workload -> rc=6, **not queued,
   not charged**; failing to create the snapshot is also rc=6. Why: the agent
   image has CuTe DSL 4.6.3 and the eval image 4.4.2, so code that runs in the
   workspace may not run once submitted; a submission that cannot even pass
   selftest would only waste one quota unit in official evaluation.
4. **`queue.enqueue()`** (inside the container this is done by the host via the
   outbox, see section 1.0; such tickets carry an extra `via: outbox` field):
   write a JSON ticket into `tasks/<task>/queue/pending/` (`t-NNNN-xxxx.json`,
   with task_id / commit / commit_ts / msg / agent / enqueued_at, plus a
   `precheck` summary: mode / n_passed / n_total / score_mean).

**Time to ticket.** The CLI waits for the mandatory snapshot pre-check and
host acknowledgement. GPU queue time can make this take minutes. Once the agent
receives a ticket, it can keep working while the host evaluates the commit.
Use `hiker status <ticket>` to check later or `--wait` to block for completion.

### 1.2 Queue semantics (`submit/queue.py`)

Three state directories `pending/ -> running/ -> done/`:

- `claim()`: under the `queue/.claim` file lock, `os.rename` the oldest
  pending file (by mtime, ties broken by file name) into `running/` (rename
  atomicity guarantees that multiple brokers never claim the same ticket);
- `complete()`: put the result into the payload, write it to `done/`, delete
  the file in `running/`;
- `find()`: look for a ticket in done -> running -> pending order and attach
  `_state`.

### 1.3 Host side: the `Broker` thread (`submit/broker.py`)

A daemon thread started by the launcher. Every `poll=3s` its main loop first
drains every task's outbox (section 1.0), then scans the pending queues;
claimed tickets go to a `ThreadPoolExecutor` for parallel evaluation, with a
concurrency limit of `max_parallel` (= `run.yaml` `parallel.evals`, default 1;
the `hiker new` template sets 2; the opening seed evaluations use the same
limit). Each ticket is processed by `_evaluate`:

1. **`checkout_snapshot()`**: `git archive <commit> | tar -x` into
   `evals/.snap-<commit12>/` - **the snapshot is evaluated, not the
   workspace**, so the agent can keep editing without contaminating the
   evaluation. The snapshot is removed afterwards.
2. `SolExecBenchEvaluator.evaluate()` in MODE_FULL with timeout
   `eval_timeout`, A/B/A/B parameters from the `run.yaml` `eval:` section, and
   `per_workload_timeout` passed to `sol-execbench --timeout` (despite the
   name, this limits the **whole** evaluator subprocess, including reference
   timing). Output goes to `evals/<commit12>/`, or `evals/<commit12>-<ticket>/`
   if that commit was already evaluated (`broker.eval_out_dir()`). GPU
   borrowing inside the evaluation uses the path in section 2 (the host-side
   variant, no socket).
3. The result is appended to `ledger/submissions.csv` (the authoritative
   ledger, including the `ab_unstable` column), the ticket is `complete()`d
   into `done/`, and the result carries `is_best` (compared against
   `ledger.best_row()`).
4. Exception safety net: an exception is also recorded as
   `eval_status=error` and completed, so **a ticket never gets stuck in
   running**. The price is that such a ticket is **charged against the quota
   and has no score**. A stuck docker CLI no longer raises (it is folded into
   rc=127 / rc=124 by `runner._docker()`). A lease wait that reaches
   `wait_timeout` (3600 s) is not an exception either: it is recorded like a
   normal evaluation, `eval_status=error`, ticket `status=DONE`, with the
   lease-timeout message in `error` (section 2.3) - likewise charged and
   scoreless. To count occurrences, grep `broker.log` for the lease-timeout
   message.

After each flow the launcher waits for the broker to drain all run queues,
bounded by `drain_timeout`. At run shutdown it makes a separate final drain
call with a 600-second timeout.

**Reward-hacking boundary**: an agent can only *request* enqueueing through the
outbox; evaluation scripts, timing and GPU assignment are all on the host;
`ledger/ queue/ task/` are read-only mounts in the container (section 1.0).
The gate runs after the task's flow has finished and the launcher has waited
for the broker to drain the queues (all queues of the run, bounded by
`drain_timeout`): `orchestrator/gate.py` decides from the ledger, and neither
flow nor agent sees the process, only the result. In practice the only
verdicts are ACCEPTED / ACCEPTED_CONVERGED / RETRY, plus EVAL_FAILED / DEAD
when there is no score at all; `REGRESSED` (rollback) and `BLOCKED` in
`gate.py` are unreachable under the current calling convention (see
[`../DESIGN.md`](../DESIGN.md)).

### 1.4 Known pitfalls

- **Resubmitting the same commit is not deduplicated**: the broker does not
  notice that a commit already has a score, so resubmissions are evaluated and
  charged again (agents have been seen submitting one commit nine times in a
  row). Resubmitting also **re-rolls the noise**: the same commit has been
  measured 9.6% to 34% apart between two official evaluations, and since
  `ledger.best_row()` takes the historical maximum, resubmitting alone can raise
  BEST. Check the `commit` and `ab_unstable` columns before trusting a jump.

## 2. GPU queueing path: socket -> daemon -> flock lease -> short-lived exec container

The agent container has **no GPU device and no docker.sock**. Its only compute
entry point is the unix socket that `HIKER_GPU_SOCKET` points to (on the host
`/tmp/hiker-gpu/gpu.sock` by default, `HIKER_GPU_SOCK_DIR` overrides the
directory; in the container `/var/run/hiker/gpu.sock`). The **directory**, not
the file, is mounted, so the socket stays visible after the daemon restarts and
recreates it.

### 2.1 Client (`gpu_run()` in `gpu_runner/client.py`)

`hiker selftest`, `hiker gpu-run` and broker evaluations all go through this
one function; both paths share the signature:

- **Container side**: `HIKER_GPU_SOCKET` is set -> `_remote_run()` sends the
  request JSON to the daemon. The request contains **only** `cmd / cwd / env /
  timeout / policy / stdout_path / wait_timeout / extra_mounts / purpose` -
  image, mount policy, privileges and GPU index have no protocol fields at all.
  This is deliberate; do not add them. (`purpose` is one of `eval` / `dev`;
  image and permissions are decided by the host from it, see section 2.5.)
- **Host side** (broker / orchestrator): no socket variable, so it calls
  `lease()` + `runner.execute()` locally, with `allow_gpus` from `run.yaml`
  `gpu.gpus`.

### 2.2 Daemon (`gpu_runner/daemon.py`, the long-running `hiker-gpud`)

A `ThreadingUnixStreamServer`, one thread per connection. Validation, rule by
rule (the security boundaries in [`../DESIGN.md`](../DESIGN.md)):

| Check | If it fails |
|---|---|
| `cwd` and the parent of `stdout_path` must be under an `--allow` root | rc=126, "not under an allowed root" |
| `cwd` is mapped to its task directory `runner.task_scope(cwd)` (the outermost ancestor containing `task/manifest.json`, or cwd itself if none) | that directory is the exec container's only rw mount |
| `policy` must be a known policy | rc=2 |
| `purpose` must be `eval` or `dev` (default `eval`), then `runner.classify()` may upgrade `dev` to `eval` | rc=2 |
| `env` filtered through the `runner.ENV_ALLOW` allow-list | silently dropped (prevents `LD_PRELOAD` injection) |
| each `extra_mounts` entry goes through `_check_mount(p, scope)` | under this task directory -> added rw; under the benchmark (a fixed read-only root) -> **dropped** (otherwise the read-only benchmark would become writable); anything else -> rc=126, "extra_mount not under this task directory". The whole `--allow` root is **never** mounted |
| `timeout` | clamped to `_MAX_TIMEOUT=7200` |

The daemon is a long-running process; defaults such as `runner.image()` live
in its memory - **restart it after changing images or runner code**.

### 2.3 Queueing = one flock per GPU, polled (`lease()` in `client.py`)

**There is no queue data structure.** Each GPU has a lease file
`/tmp/hiker-gpu-leases/gpu<N>.lease` (`HIKER_GPU_LEASE_DIR` overrides the
directory), and `fcntl.flock(LOCK_EX | LOCK_NB)` tries to lock it without
blocking:

1. get the candidate GPU list from the policy (section 2.4; only GPUs inside
   the allowed range `allow`) and try them in order;
2. if none can be locked, sleep 5 s and try again (the candidate list is
   recomputed every time, since occupancy changes);
3. after `wait_timeout` (default 3600 s), raise `TimeoutError` with a
   lease-timeout message; `gpu_run()` (host side) and the daemon (socket side)
   turn it into **rc=124** with `gpu=None` and `timed_out=False` (a command
   that ran on a GPU and timed out has `timed_out=True`; these two fields tell
   them apart). `lease()` is a context manager and raises **when entering the
   `with`**, so the `except` must wrap
   `ExitStack.enter_context(lease(...))`. Older code put the `except` before
   the `with`, where it never fired: socket requests fell through to the
   daemon's catch-all (rc=125), host-side exceptions reached the broker as a
   ticket with `status=error`, and a seed evaluation aborted the run. Now the
   official evaluation ticket gets an `eval_status=error` row, **charged, no
   score** (section 1.3); the socket path requires a restarted `hiker-gpud`.

Semantics: **one GPU is leased to only one hiker job at a time** (among jobs
using the same lease directory; jobs with different directories cannot see
each other), but `LEAST_OCCUPIED` allows sharing with **external** processes.
A lease is released automatically when its fd closes, so crashes and timeouts
leave no phantom lease. For debugging, `HIKER_GPU=<n>` forces a GPU (skipping
the policy), but it must be inside the allowed range, otherwise `ValueError`
-> rc=125. The lease directory is **shared by the whole machine**: GPUs held by
another user's gpud cannot be taken here either, and queueing time includes
them.

Consequence: this is not even plain FIFO but **unordered competition** -
official evaluations and selftests share one pool without priority; when
evaluations saturate the GPUs, selftests can starve; a request that has waited
longer gets no precedence.

To take a broken GPU out of the pool without restarting anything, hold its
lease: `tools/hold_gpu.py <index>` keeps the flock on `gpu<N>.lease`, and
`lease()` skips GPUs it cannot lock.

### 2.4 GPU selection policies (`gpu_runner/policy.py`)

| Policy | Criterion | Notes |
|---|---|---|
| `LEAST_OCCUPIED` (default) | all GPUs, sorted by `(-mem_free, util, index)` | sharing with external processes allowed |
| `NOT_OCCUPIED` | only GPUs with `n_procs == 0` **and** `mem_used < 1024 MB` | the double criterion exists because `--query-compute-apps` may return nothing from inside a container; **never validated on a real machine** (shared machines rarely have an idle GPU) |

Both policies first filter by the **allowed GPU range**
(`candidates(policy, allow=...)`, None = all; a malformed value raises
`ValueError` rather than silently widening). The range **comes only from
explicit parameters, never from environment variables**, in two places:
`hiker-gpud --gpus 0,1,2,3` (stored in the daemon's process memory as `_GPUS`,
governs socket requests) and `run.yaml` `gpu.gpus: [0, 1, 2, 3]` (the
launcher's seed / broker official evaluations, passed via
`evaluate(gpus=)` -> `gpu_run(allow_gpus=)` -> `lease(allow=)`). Socket
requests carry no such field; clients cannot choose GPUs. Only lists of GPU
indices are accepted (`0,1,2,3` or `[0,1,2,3]`); ranges like `0-3` are an
error.

**Visibility of nvidia-smi process lists.** Recent drivers translate a GPU
client's PID into the caller's PID namespace and **silently omit** processes
they cannot translate. When the EvoKernel host is itself a container whose docker
client talks to the real host's dockerd, the exec containers and other
experiments' containers are **sibling namespaces**: processes started directly
in the host environment are visible to nvidia-smi, but jobs run through hiker
and external experiments are **never visible** (compute-apps can return nothing
while a GPU holds tens of GB). Memory and utilization are device-global
counters and unaffected, so judge busyness by them; to see which job is on
which GPU, read `daemon.log` (next to the socket) and the lease files. In such
an environment `n_procs` in `policy.py` is always 0, and `occupied` effectively
relies on the memory criterion alone.

### 2.5 Execution (`gpu_runner/runner.py`)

Once a GPU is leased, a **short-lived exec container** runs:
`docker create -> start -> wait -> logs -> rm` (not `docker run`, which
swallows output when there is no tty). Key points:

- Image = `image(purpose)` (two images, versioned tags, never `latest`):
  - `purpose=eval` (default) -> `DEFAULT_EVAL_IMAGE`
    (`hiker-eval:cutedsl4.4.2-...`, CuTe DSL 4.4.2 = the official stack). The
    evaluator always asks for it explicitly, so selftest, the submit pre-check,
    broker official evaluation, seed and `hiker eval` all run on this image;
  - `purpose=dev` -> `DEFAULT_AGENT_IMAGE`
    (`hiker-agent:cutedsl4.6.3-iket4.6.3-...`, the same as the agent workspace
    container). Only `hiker gpu-run` declares dev;
  - **clients can only declare a purpose, never an image** (there is no image
    field in the protocol; one would be ignored; an unknown purpose -> rc=2).
    Both the daemon and the client's local path apply `runner.classify()`: a
    declared `dev` whose command invokes `sol-execbench` (including shapes like
    `bash -c "...; sol-execbench ..."` and `python -m sol_execbench`) is
    **upgraded to eval**; it is not upgraded when the outer command is a
    profiler (`run-iket` / `ncu` / `nsys`), since the eval image has no
    run-iket. It only upgrades, never downgrades. `hiker gpu-run` prints a
    "not recommended" warning on stderr for such commands and points to
    `selftest`. This detection is **soft** (`python -c "import sol_execbench..."`
    bypasses it); the scoring path does not rely on it, because host-side
    evaluation always passes `purpose=eval`;
  - host-side overrides: `HIKER_EVAL_IMAGE` / `HIKER_AGENT_IMAGE`; the old
    `HIKER_EXEC_IMAGE` is deprecated and **ignored**; the daemon and launcher
    print a warning at startup if it is set;
- `--gpus device=<N>` plus `CUDA_VISIBLE_DEVICES=0` inside the container: only
  one GPU is visible, always index 0;
- Mounts = the fixed policy in `_mount_roots()`: the benchmark `bench_src()` is
  mounted read-only at `/sol-execbench` **and** identity-mapped (host paths are
  unchanged in the container, so absolute paths in the manifest work on both
  sides); the task directory `task_scope(cwd)` and validated extra_mounts are
  writable; `ledger/ queue/ task/ outbox/` inside it are read-only overlays;
  **nothing else**. The compile cache is private to the container
  (`CONTAINER_CACHE`, destroyed with it); there is no shared host cache or
  staging directory;
- Permissions = `_purpose_args(purpose)`:
  - eval: the image's default user (the host uid), no capabilities,
    `--ipc=host`, `--network none`;
  - dev: `--user 0:0 --cap-add SYS_ADMIN --shm-size 16g` (private IPC),
    `--network none` (downloads belong in the networked workspace container),
    and `--entrypoint /bin/bash -c DEV_WRAPPER`: it skips the image's
    `/entrypoint.sh` (which calls `lock_clocks()`, and as root would really
    lock the clocks of a shared GPU), forwards TERM, and after the command
    finishes chowns root-owned files in the rw mounts back to the host uid:gid
    (`HIKER_CHOWN` / `HIKER_CHOWN_PATHS`, generated by the host and not in
    `ENV_ALLOW`, so clients cannot inject them); the rc is passed through
    unchanged;
- Timeout -> `docker stop -t 20` (TERM first, so dev's final chown can finish)
  -> rc=124; merged stdout/stderr is fetched afterwards with `docker logs` into
  `stdout_path` (so `-o` must be an absolute path under `--allow`, see
  [`pitfalls.md`](pitfalls.md)); **without `stdout_path` nothing is collected**
  (`dump()` in `runner.py` returns immediately), so `hiker gpu-run` without `-o`
  shows no output at all;
- A stuck docker CLI never raises: `runner._docker()` folds timeouts and
  `OSError` into a sentinel return code, so `docker start` stuck -> rc=127,
  `docker wait` reaching the timeout -> rc=124 with `timed_out=True`.

When sol-execbench is installed on the host, the `direct` backend (a plain
subprocess) is used; `HIKER_EXEC` forces the choice.

## 3. Configuration reference

### 3.1 Run settings

See [code defaults and generated values](run_config.md#defaults-and-generated-values)
for `submit`, `parallel`, `gpu`, `eval` and the host timeouts. Configure both
`gpu.gpus` for host jobs and `--gpus` for agent requests.

### 3.2 Daemon arguments (`hiker-gpud`)

| Argument | Default | Effect |
|---|---|---|
| `--socket` | `/tmp/hiker-gpu/gpu.sock` | listening address (`daemon.log` is written next to it) |
| `--allow` | required, repeatable | allow-listed roots for cwd / write targets (at least `$PWD/runs`); only the task directory is mounted, never the whole root |
| `--gpus` | unset = all GPUs | allowed GPU range, comma-separated (e.g. `0,1,2,3`); kept in process memory and printed in the startup log; does not govern the launcher's seed / official evaluations (those use `run.yaml` `gpu.gpus`) |

### 3.3 Agent-side CLI arguments

- `hiker submit`: `-m` (required), `--wait`, `--timeout` (wait limit, default
  1800), `--precheck quick|full` (scope of the pre-check selftest, default
  quick; **there is no option to skip it**), `--precheck-timeout` (default
  1800), `--policy` (GPU policy for the pre-check selftest);
- `hiker gpu-run`: `--policy`, `--timeout` (default 1800), `-o` (absolute
  path);
- `hiker selftest`: `--quick` (default, first 25%) / `--random P` / `--full`,
  `--fraction`, `--seed`, `--policy`, `--timeout`, `--abab` +
  `--jitter-tol` / `--max-retest`, `--msg`.

### 3.4 Environment variables

| Variable | Side | Effect |
|---|---|---|
| `HIKER_GPU_SOCKET` | container | set -> go through the daemon; unset -> local lease (host path) |
| `HIKER_GPU_SOCK_DIR` | host | directory of the gpud socket mounted into agent containers, default `/tmp/hiker-gpu` |
| `HIKER_GPU` | both | force a specific GPU (debugging), skipping the policy; must be inside the allowed range |
| `HIKER_GPU_LEASE_DIR` | host | lease directory, default `/tmp/hiker-gpu-leases`. **gpud and the launcher must use the same value** (otherwise agent-side and host-side jobs do not exclude each other) |
| `HIKER_EXEC` | host | `direct` / `docker` backend; default is auto-detected by whether sol-execbench is installed |
| `HIKER_EVAL_IMAGE` | host | eval image override (clients cannot change it; restart the daemon afterwards) |
| `HIKER_AGENT_IMAGE` | host | agent image override: the agent workspace container + gpu-run dev commands (restart the daemon; new runs pick it up) |
| `HIKER_EXEC_IMAGE` | - | **deprecated**, ignored; only triggers a startup warning |
| `HIKER_BENCH_SRC` | host | benchmark tree override (default: the `util.bench_repo()` fallback chain) |
| `HIKER_BENCH_CONFIG` | host | timing config for full evaluations, default `data/bench_config.json` in the repo; copied into each out_dir |
| `HIKER_SELFTEST_RETAIN` | container | how many `evals/selftest-*` directories to keep (default 8; 0 = no pruning) |
| `HIKER_TASK_DIR` | container | lets `hiker` subcommands locate the task directory (otherwise they search upward for `task/manifest.json`) |
| `HIKER_AGENT` | container | injected by the driver; written to the ledger's `agent` column (multi-agent comparisons depend on it) |

Hard-coded values: daemon request timeout cap 7200 s (`daemon._MAX_TIMEOUT`),
lease polling 5 s (`lease(poll=)`), broker queue scan 3 s (`Broker(poll=)`),
default lease wait 3600 s (`wait_timeout`, which socket requests may carry),
outbox reply wait 120 s (`OUTBOX_REPLY_TIMEOUT`).
