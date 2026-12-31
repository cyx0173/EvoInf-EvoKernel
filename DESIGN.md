# EvoKernel design

EvoKernel coordinates coding agents on GPU kernel tasks. The host schedules
Claude Code, Codex and Antigravity sessions, evaluates submitted commits and
records the scores and run history needed to compare workflows. The `hiker` CLI
supports both SOL-ExecBench tasks and custom operators.

This document explains the architecture and the reasoning behind each decision.
Record design changes here first. For day-to-day use, start with the
[README](README.md). See the [flow SDK](docs/flow_abstraction.md),
[exit codes](docs/return_code.md) and [submission and GPU scheduling](docs/submit_and_gpu.md)
for implementation details.

---

## 1. Key decisions

| # | Topic | Decision |
|---|---|---|
| 1 | Speed relative to SOL | `speedup_vs_sol = sol_ms / latency_ms`. A ratio of 1.0 reaches SOL. Local measurements can exceed 1.0 |
| 2 | Submission timing | Wait for the snapshot pre-check and enqueue acknowledgement, then return a ticket. Use `--wait` to wait for the official result |
| 3 | Explaining the outer scheduler | A built-in skill covers the environment, SPEC gives task facts, the round prompt sets the role and deadline, and CLI help lists the flags |
| 4 | Git granularity of `submit/` | **One git repo per task** |
| 5 | Orchestrator language | **Python**. Everything shared by flows lives in an SDK; `flow.py` contains orchestration only |
| 6 | Task vs. evaluation parallelism | **Both parallel**; submissions queue on the evaluation side |
| 7 | What "baseline" means | The **number** `baseline_latency_ms` from the benchmark's pre-recorded workload table, not a starting kernel |
| 8 | Configuration | **One file, `run.yaml`**. Agent configuration is **a parameter of the flow**, not a top-level field |
| 9 | Location of runs | `runs/` inside the repo, gitignored |
| 10 | Agent drivers | **claude, codex and agy** all implemented (plus a zero-cost `script` driver for smoke tests) |
| 11 | GPU policy | Two policies; **default `LEAST_OCCUPIED`**; `NOT_OCCUPIED` implemented but hard to validate on shared machines |
| 12 | Multiple agents | **The flow decides**; the SDK only provides multi-agent primitives |
| 13 | State persistence | **The flow decides** what to persist and whether to persist; **no size limit**, but sizes are measured |
| 14 | Submission quota | In `run.yaml`; default **50 submissions / at least 2 minutes apart** |
| 15 | Quick-test granularity | Default: **the first 25%** of workloads (fixed); `--random p` samples a random fraction |
| 16 | GPU execution model | **Script submission**: one command in, rc + output out. No long-lived interactive GPU sessions |
| 17 | GPU execution backend | **Short-lived exec containers**, started by a host daemon per request |

Consequences of decision 7 (important):

- There is no per-task tree of pre-written solutions to carry around. The
  benchmark is a git submodule pinned to an upstream commit; the repo contains
  no generated artifacts inside it.
- The starting kernel is derived mechanically from the task's
  `reference.py` (section 11.1).
- **The baseline is not the reference.** The pre-recorded baseline is an
  optimized, unpublished implementation measured by the benchmark authors on
  SM100 GPUs with clocks locked at 1500 MHz. It is the scoring **anchor** that makes
  results comparable to the official leaderboard. The task's torch
  `reference.py` is only the agent's starting point. Even on identical
  hardware the live reference will not equal the baseline, and on older
  hardware the live reference can be several times slower. **Never use a live
  reference timing as the baseline.** Doing so would give a kernel that ties
  the reference a score of 0.5 regardless of its performance against the
  benchmark baseline.

---

## 2. Design rationale

### 2.1 Measuring progress

The host gate compares official scores and considers the flow's exit reason.
An edit can make a kernel slower, and a converged agent can reasonably leave
the code unchanged. Workspace fingerprints track editing activity between rounds.
The [gate contract](#54-gate-contract) defines how scores determine the verdict.

### 2.2 Preserving run state

The launcher stores the consecutive `DEAD` count and abort state in
`runs/<run-id>/state.json`. Restarting the launcher preserves the count, so the
circuit breaker still trips when the run reaches `gate.max_dead_ops`.

### 2.3 Managing context across rounds

Each task has a separate brief, round logs and handoff files. The flow chooses
which notes to carry forward. The SDK logs state file sizes each round so an
operator can spot growing context costs without imposing a fixed size limit.

### 2.4 Keeping responsibilities separate

The launcher consumes structured flow results. Model settings live in `run.yaml`,
the host controls mounts and device access, and each GPU lease covers one job.
These boundaries let flows change their prompts and scheduling independently of
the evaluator. See [pitfalls](docs/pitfalls.md#design-checks) for failure cases.

---

## 3. Architecture

```
                    +------------------- run plane --------------------+
                    | runs/<run-id>/                                   |
                    |   run.yaml   .agent-home/   state.json           |
                    |   tasks/<task>/{task, submit(git), state, evals} |
                    |   ledger/{selftest.csv, submissions.csv}         |
                    +------+-------------------------------+-----------+
           Task contract   |                               |  Flow contract
         +-----------------v------+          +-------------v-------------+
         | bench plane            |          | flow plane                |
         |  SOL-ExecBench (submod)|          |  flows/<name>/flow.py     |
         |  + adapter -> result   |          |  + prompts/               |
         +-----------+------------+          +-------------+-------------+
                     |                                     |
                     |        +-------------------+        |
  official eval      +--------+  control plane    +--------+  selftest
  (host-initiated)            | orchestrator      |
                              | + submit broker   |
                              +---------+---------+
                              +---------v----------+
                              | infra: gpu_runner  |
                              | (hiker-gpud)       |
                              +--------------------+
```

| Layer | Knows | Does not know |
|---|---|---|
| flow | SPEC.md, the `submit/` directory, the `selftest` / `submit` verbs, the budget, its own agent list | that sol-execbench exists, how scores are computed, where GPUs come from |
| bench adapter | how to evaluate and how to score | who is optimizing, how many agents, how many rounds |
| orchestrator | the plan, the gate, run state, the ledgers | what the kernel looks like, what the agent said |
| gpu_runner | GPU occupancy and leases | whether a command is an official evaluation or a selftest (beyond the declared `purpose`) |

Flows can read official scores to schedule work. For example, the staged
lowering flows advance after a measured plateau. The SDK can put recent scores
in the next prompt, and agents can also query `hiker status`. Only the host
evaluates official submissions and applies the gate. The launcher uses the
structured flow result, including its exit reason, without parsing round logs.

---

## 4. Repository layout

```
EvoInf-EvoKernel/
+-- DESIGN.md  README.md  AGENTS.md  pyproject.toml   # installs the `hiker` and `hiker-gpud` CLIs
+-- src/hiker/
|   +-- cli/main.py            # hiker run / new / eval / selftest / submit / status / gpu-run / gpus / report
|   +-- orchestrator/
|   |   +-- launcher.py        #   plan execution, parallel scheduling, resume, circuit breaker, container lifecycle
|   |   +-- plan.py            #   run.yaml -> execution plan (validation, path normalization)
|   |   +-- gate.py            #   acceptance gate (section 5.4)
|   |   +-- state.py           #   run-level persistent state (single source of truth)
|   |   +-- ledger.py          #   ledger reads/writes and idempotent run-level merge
|   +-- flow/                  # SDK shared by all flows
|   |   +-- base.py            #   Flow base class, TaskHandle, Agent, build_agents
|   |   +-- drivers/           #   claude / codex / agy / script drivers (one round() interface)
|   |   +-- budget.py          #   budget, round classification, backoff, effort ladder
|   |   +-- vcs.py             #   git wrapper: commit, tag, index.lock backoff, tree fingerprint
|   +-- bench/
|   |   +-- contract.py        #   TaskProvider / Evaluator abstractions + result schema
|   |   +-- adapters/sol_execbench/
|   |       +-- provider.py  evaluator.py  scoring.py  workloads.py  kernel_seed.py
|   +-- submit/
|   |   +-- broker.py          #   host side: consume queue -> official eval -> ledger
|   |   +-- queue.py           #   file queue (pending / running / done)
|   |   +-- outbox.py          #   agent -> host request box (ledgers are read-only to agents)
|   |   +-- quota.py           #   quota / interval check shared by both sides
|   +-- gpu_runner/
|   |   +-- client.py          #   gpu_run() and lease()
|   |   +-- policy.py          #   LEAST_OCCUPIED / NOT_OCCUPIED, GPU allow-list parsing
|   |   +-- runner.py          #   short-lived exec containers, images, mounts, permissions
|   |   +-- daemon.py          #   hiker-gpud: unix-socket front end with request validation
|   +-- infra/container.py     #   per-run agent workspace container
+-- bench_repo/                # git submodule: SOL-ExecBench, pinned, read-only, unmodified
+-- data/                      # pre-recorded workload table, full-eval timing config
+-- flows/<name>/flow.py + prompts/   # names may be nested (flows/<group>/<name>/)
+-- skills/                    # skills mounted into agent containers (hiker-framework, KernelWiki, ...)
+-- infra/                     # Dockerfile, build.sh, container.sh, claude-settings.json skeleton
+-- runs/                      # gitignored
```

---

## 5. Contracts

### 5.1 Task contract

`task/manifest.json` is the flow's only entry point:

```json
{
  "task_id": "L1/011_rotary_position_embedding",
  "spec": "task/SPEC.md",
  "submit_dir": "submit",
  "entry": { "file": "kernel.py", "symbol": "run" },
  "objective": { "metric": "score_mean", "direction": "maximize", "par": 0.5,
                 "note": "0.5 = tie baseline_latency_ms; 1.0 = reach SOL" },
  "budget_seconds": 7200,
  "submit_policy": { "max_submissions": 50, "min_interval_seconds": 120 },
  "commands": { "selftest": ["hiker","selftest"], "submit": ["hiker","submit"],
                "status": ["hiker","status"] }
}
```

Every adapter produces the same evaluation result schema:

```json
{ "schema_version": 1, "status": "ok|partial_fail|error", "mode": "full|quick",
  "n_passed": 16, "n_total": 16, "score_mean": 0.7696,
  "latency_geomean_ms": 0.002066, "speedup_vs_sol_geomean": 0.311,
  "detail_csv": "evals/<commit>/detail.csv",
  "eval_meta": { "gpu": 3, "duration_s": 51, "hardware": "...",
                 "commit": "abc1234", "image": "...", "ab": {...},
                 "started_at": "...", "ended_at": "..." },
  "error": null }
```

### 5.2 Flow contract

A flow is a Python class that **only orchestrates**. Agent configuration is a
flow parameter:

```yaml
# runs/<run-id>/run.yaml
flow:
  name: flame_chase_variants/basic
  agents:                       # interpreted by the flow; meaning differs per flow
    - {driver: claude, model: <model>, effort: high}
    - {driver: codex,  model: <model>}
  max_round_secs: 2700          # optional; default = half the task budget
  min_round_secs: 300
parallel: { tasks: 4, evals: 2 }
gate:     { eps: 0.005, max_dead_ops: 3 }
gpu:      { policy: LEAST_OCCUPIED, gpus: [0, 1, 2, 3] }
submit:   { max_submissions: 50, min_interval_seconds: 120 }
eval:     { abab: true }
select:
  categories: { L1: { budget: 2h } }
  operators:  [ { name: L1/011_rotary_position_embedding, budget: 45m } ]
```

**Provided by the SDK (shared by all flows; flows must not reimplement):**

- launching agent processes inside the run container, timeouts and reaping,
  stdout capture, multi-agent session pool
- driver abstraction (claude / codex / agy / script), model and effort resolution,
  effort degrade ladder and restore
- infrastructure-failure classification (API error / empty output / non-zero
  exit), exponential backoff
- budget accounting, per-round logs, state-file IO and **size measurement**
- git wrapper (including `index.lock` backoff, section 5.3), idle detection via
  a content fingerprint of `submit/`
- `flow_result.json` generation

**Left to `flow.py`:** how many agents and in what order, how prompts are
assembled, when to stop, serial vs. concurrent, what to persist.

`flow_result.json` (written by the SDK):

```json
{ "flow": "flame_chase_variants/basic", "rounds": 24, "rounds_with_progress": 11,
  "rounds_idle": 9, "infra_failures": 3, "rounds_timeout": 1,
  "exit_reason": "converged|budget_exhausted|infra_failure|...",
  "wall_secs": 7190.2, "state_bytes": {...},
  "per_agent": { "a0": {...}, "a1": {...} }, "head": "<commit>" }
```

`infra_failures` counts only model/API failures; rounds killed at the round
timeout are counted separately as `rounds_timeout`, both at the top level and
per agent. Mixing the two once made "the sub-agents are too slow" read as "the
provider is unreliable" - opposite remedies.

For a flat official score, `exit_reason: "converged"` tells the gate to seal
the task. Without a scored row, the no-score rules in section 5.4 still apply.

### 5.3 Concurrent writes and git

Decision: **no file-level locking in the workspace.** In flows where agents
share a workspace, overwriting each other and reading each other's half-written
files are part of the experiment; the SDK does not interfere.

Two places cannot be lock-free physically; both are handled by **backoff and
retry rather than mutual exclusion**, so agents still never coordinate:

| Conflict | Reality | SDK handling |
|---|---|---|
| `git commit` | git uses `.git/index.lock`; a concurrent second commit **fails hard** (`Unable to create index.lock: File exists`) | `vcs.git()` detects it and retries with random backoff (6 attempts). First come, first committed; the other commit naturally includes whatever the first agent had written |
| quota counting / ledger appends | concurrent increments lose counts; concurrent CSV appends interleave | short critical sections under a **file lock on the ledger/queue**, not on the workspace, so agent independence is unaffected |

The agent prompt / SPEC tells agents that another agent may be writing to the
workspace concurrently, files may be half-written, and a commit may include
the other agent's changes.

### 5.4 Gate contract

Input: **the task's official score sequence in `submissions.csv`** plus
`flow_result.json`. No file hashes.

Design table:

| Best official score vs. pre-attempt best (incl. seed) | `exit_reason` | Verdict | Action |
|---|---|---|---|
| no previous score | any | `ACCEPTED` | tag `best`, seal |
| improved by more than `gate.eps` | any | `ACCEPTED` | tag `best`, seal |
| flat | `converged` | `ACCEPTED_CONVERGED` | **seal, never rerun** |
| flat | anything else | `RETRY` | keep; a later `hiker run` on the same run directory reruns the task |
| **regressed** | any | `REGRESSED` | check out the historical best commit |
| rows exist but no successful score | any | `EVAL_FAILED` (or `BLOCKED` when evaluation retries are exhausted) | - |
| no ledger rows at all | any | `DEAD` | counts toward the circuit breaker |

Under the current calling convention only five verdicts are reachable:
ACCEPTED / ACCEPTED_CONVERGED / RETRY / EVAL_FAILED / DEAD. The best score is
the maximum over all `ok` / `partial_fail` ledger rows, which can never fall
below the pre-attempt best, so the delta is always >= 0 and `REGRESSED`
(automatic rollback) cannot fire. `BLOCKED` requires an
`eval_retries_exhausted` flag that no caller passes. Whether to make rollback
meaningful again is a policy question left open.

Terminal verdicts (`gate.TERMINAL`) are skipped when a run is restarted; others
start a new attempt with a full budget and retain their workspace, state and ledgers.

- The circuit-breaker counter (`max_dead_ops` consecutive DEAD tasks -> ABORT)
  lives in **`runs/<run>/state.json`** and is **not reset by launcher
  restarts** (see [run state](#22-preserving-run-state)).
- `summary.tsv` is **recomputed idempotently** from the ledgers, never
  appended.

### 5.5 Bench adapter contract

```python
class TaskProvider(ABC):
    def list_tasks(self, selector) -> list[TaskId]: ...
    def materialize(self, task_id, dest: Path) -> None: ...   # SPEC.md + manifest.json + seed kernel

class Evaluator(ABC):
    def evaluate(self, task_dir: Path, *, mode: Literal["full","quick"],
                 subset: WorkloadSubset | None, gpu_lease) -> EvalResult: ...
```

Switching benchmarks means writing a new adapter; flows, orchestrator and
ledgers are untouched.

`materialize()` rewrites `task/SPEC.md` and `manifest.json` on every
`hiker run` (the hardware line in SPEC.md is detected from the actual host via
the accelerator backend, never hard-coded). It writes the seed `kernel.py` /
`solution.json` only when **neither** exists, so a task whose deliverable is no
longer `kernel.py` (for example, a CUDA source) is not reset to the seed when a
run is resumed or forked.

**Custom ops** (details in [`docs/custom_ops.md`](docs/custom_ops.md)) reuse
the same adapter rather than adding a second one: a user-defined operator is a
directory in the SOL-ExecBench problem format under `ops/<Category>/<name>/`,
so the stock `sol-execbench` evaluator grades it unchanged. Three things differ:

- **The yardstick.** A custom op has no pre-recorded table, so each workload's
  baseline is the recorded `baseline_ms` if given, else `baseline.py` (a
  faster implementation), else the torch reference. Measured baselines are
  timed **once**, on the host, before any agent exists, and frozen in
  `task/baseline_measured.csv`. Re-measuring per evaluation would make the
  anchor drift with machine load, which is exactly the problem the
  pre-recorded baseline solves for SOL-ExecBench.
- **The metric.** `sol_score` needs a SOL time for every workload; without one
  the task is scored by mean speedup over baseline (failures = 0).
  `EvalResult.metric` and the ledgers record which.
- **The evaluator.** An optional `eval.py` with the `sol-execbench` command
  line and trace contract replaces it for operators the stock evaluator cannot
  handle. It always runs from the read-only task copy.

`baseline.py` is the yardstick, not a hint: it is never staged into the task,
the agent container masks `ops/`, and the timing copy is deleted right after
the measurement.

### 5.6 GPU runner contract

```python
def gpu_run(cmd: list[str], *, cwd, timeout: int,
            policy: Literal["LEAST_OCCUPIED","NOT_OCCUPIED"] = "LEAST_OCCUPIED",
            gpus: int = 1, env=None, stdout_path=None, wait_timeout=3600.0,
            extra_mounts=(), purpose: Literal["eval","dev"] = "eval",
            allow_gpus=None) -> GpuRunResult:
    """Host side: take a local lease and run. Container side: send the request
    over the unix socket to hiker-gpud. Same signature on both sides."""
```

Cards are listed and exposed through the accelerator layer
(`gpu_runner/accel.py`, see [`docs/accelerators.md`](docs/accelerators.md)):
one backend per vendor (NVIDIA, Huawei Ascend, Hygon DCU, Moore Threads,
MetaX) provides the card list, the model description and the docker flags that
expose one card. NVIDIA, Hygon DCU and Huawei Ascend are verified on hardware.

- `LEAST_OCCUPIED` (default): sort by free memory, **sharing with external
  processes allowed**.
- `NOT_OCCUPIED`: **require an idle GPU** (no processes and almost no memory
  used); otherwise wait in the queue, never degrade to sharing. Implemented but
  hard to validate on machines with constant external load.
- One GPU is leased to at most **one EvoKernel job at a time** (via a per-GPU
  `flock`); the lease is released automatically when the file descriptor
  closes, so crashes never leave a phantom lease.

**Execution model = script submission.** Every GPU operation is "submit one
command, get back the exit code + output + lease metadata". **There is no
long-lived interactive session**: a long lease would break the single source of
truth about who holds a GPU, and during the lease the agent could do anything
on the card, bypassing time and concurrency accounting. Agents that need
exploratory debugging write a script and submit it several times (`selftest` is
itself a high-frequency channel).

**Backend = short-lived exec containers:**

```
agent container (no GPU device, no docker.sock)
  +- gpu_run() -> connect(unix socket) --+
                                         |
host daemon hiker-gpud (owns docker.sock and NVML) <-+
  +- validate the request, take a lease on GPU N according to policy
  +- docker create/start --gpus device=N <image chosen by purpose> <cmd>   <- new container per request
  |     mounts: benchmark (ro) + this task's directory (rw), nothing else
  +- timeout -> docker stop; container exits -> lease released (process dies = GPU returned)
  +- return rc / output / {gpu, duration, queue wait, GPU snapshot, purpose, image}
```

Short-lived containers close three holes at once: GPU isolation is decided at
a single point (the daemon); **lease lifetime = container lifetime**, so no
"pick a GPU and walk away"; and crashes or timeouts leave no stray process
holding memory.

**Security boundaries (check each one when changing this code):**

1. The agent container contains **only the gpu_runner unix socket, never
   `docker.sock`** - otherwise the agent effectively has host root.
2. The request **allow-list** is `cmd / cwd / env / timeout / policy /
   stdout_path / wait_timeout / extra_mounts / purpose`. Image, mounts,
   `--privileged`, capabilities, user, network and GPU index are **all
   generated by the daemon**; there are no protocol fields for them, and extra
   fields are dropped.
3. **Permissions are decided by the host from the declared `purpose`; the
   client can only declare it.**
   - `eval` (default): the eval image, the image's default user (the host uid),
     no capabilities, `--network none`.
   - `dev` (only `hiker gpu-run` declares it): the agent image, root +
     `SYS_ADMIN` (needed by `ncu` to read performance counters), private IPC,
     `--network none`; a wrapper skips the image entrypoint (which would lock
     the clocks of a shared GPU) and chowns root-owned outputs back to the host
     uid at the end.
   - A `dev` request whose command invokes the evaluator (`sol-execbench` or
     `-m sol_execbench`, not wrapped by a profiler) is **upgraded to `eval`**
     by `runner.classify()`. It only ever upgrades, never downgrades, and both
     the daemon and the host-local path apply it, so "run the evaluator as
     root" is not possible.
4. `cwd` and `stdout_path` must resolve (realpath, symlinks removed) under the
   daemon's `--allow` roots. The writable mount is **only the task directory
   containing `cwd`** (`runner.task_scope()`); any `extra_mount` outside that
   directory is rejected. Inside it, `ledger/ queue/ task/ outbox/` are
   overlaid read-only.
5. `env` is filtered through `runner.ENV_ALLOW` (blocks `LD_PRELOAD`-style
   injection).
6. **GPU range is decided by the host**: `hiker-gpud --gpus` for socket
   requests and `run.yaml gpu.gpus` for the launcher's seed / official
   evaluations. The protocol has no field for it; even a forced `HIKER_GPU`
   outside the range is an error.
7. The socket is mounted as a **directory, not a single file**: a single-file
   bind turns into a dead inode once the daemon restarts and recreates the
   socket.
8. The daemon caps request timeouts.

Not yet implemented: per-run socket directories (caller identity is currently
inferred from the `--allow` roots plus the task directory, not from which
socket was connected), and per-run concurrency limits in the daemon.

### 5.7 Agent workspace container (one per run)

**Each run gets its own container**, created by the launcher when the run
starts and destroyed with `docker rm -f` when it ends, including on crashes
(`src/hiker/infra/container.py`; thin host wrapper `infra/container.sh`). The
name is `hiker-run-<first 12 hex chars of sha1(resolved run dir)>`:
deterministic and traceable; rerunning the same run reuses the name (after
removing any leftover).

Why not one long-lived container:

- **Isolation between runs.** The repo is mounted read-only; an empty
  directory is mounted over the whole `runs/` tree, and only **this run's
  directory** is mounted back (writable). Docker orders mounts by destination
  depth, deeper on top, so inside the container `runs/` shows only this run.
  The mask directory must be writable (docker needs to create the sub-mount
  point in it), but it is a private empty directory, so writing into it reveals
  nothing.
- **Artifacts survive.** The container's `/root/.claude`, `/root/.codex` and
  `/root/.gemini` are mounted from `runs/<id>/.agent-home/{claude,codex,agy}`, so session transcripts
  remain in the run directory after the container is destroyed; analysis tools
  read them directly.
- **Credential isolation.** `.agent-home/claude/settings.json` is copied from
  the in-repo skeleton `infra/claude-settings.json`, which deliberately contains
  **no API key or base URL**, and the host `~/.claude` is never mounted. Reason:
  the `env` block in claude's settings **overrides** process environment
  variables. With host settings mounted, the `base_url` / `api_key_env` from
  `run.yaml` (injected by the driver via `docker exec -e`) were silently
  ignored, making "two runs on two providers" impossible to configure; the
  agent could also read every host session transcript. Keys and URLs now have
  exactly one source: `run.yaml` + the run's `secrets.env` -> driver-injected
  environment. Anything added to the skeleton's `env` block would override the
  run's declaration.
- **Reaping.** On SIGTERM/SIGINT and in `finally`, the launcher runs
  `docker rm -f`, which kills every agent process in the container at once. A
  `finally` block alone is not enough: **the default action of SIGTERM
  terminates the process without running `finally`**, which once left
  orphaned containers whose agents kept spending tokens. The signal handler
  therefore destroys the container, stops the broker, merges the ledgers and
  calls `os._exit(130)`; it does not raise, because worker threads may be
  blocked on an agent round for hours and a normal shutdown would wait for them.

The security boundary matches the GPU runner and only ever narrows: **no GPU
(`--gpus` is never passed), no docker.sock.** Compute is reachable only through
`/var/run/hiker/gpu.sock`. Ledgers, queues, the task statement and run state
are read-only overlays (section 7.2).

Every `skills/<name>/SKILL.md` makes that skill available read-only under
`/root/.claude/skills/`, `/root/.codex/skills/` and
`/root/.gemini/antigravity-cli/skills/`. The repository includes
`hiker-framework`. The three recommended external skills are optional.

#### Images

The Docker backend separates profiling from scoring. `hiker-agent` supplies
the interactive toolchain and IKET. `hiker-eval` uses the benchmark's CuTe DSL
version for checks and official measurements. A mandatory pre-check can catch
an incompatible API before spending quota. A host with `sol-execbench` available
on PATH can select the direct execution backend automatically.

See [Images](docs/images.md) for versions, build arguments, overrides and the
limits of image tags. Record actual CLI versions and image IDs with each experiment.

---

## 6. Flows

All flows share the SDK's round loop, failure backoff and budget accounting;
they differ only in **scheduling** and **persistence**. The class hierarchy,
hard constraints and how to write a new flow are in
[`docs/flow_abstraction.md`](docs/flow_abstraction.md). The three original
shapes:

### 6.1 `ralph_loop_variants/basic`: single agent, serial rounds

- One agent, many serial rounds; memory across rounds lives in state files
  (`state/STATE.md` + `state/JOURNAL.md`), **no size limit**.
- Stops when the budget is exhausted or after N consecutive idle rounds
  (`exit_reason=converged`).

### 6.2 `flame_chase_variants/basic`: round-robin relay

- A multi-agent `ralph_loop_variants/basic`: round i is run by `agents[i % len(agents)]`;
  with one agent it degenerates into it.
- **Strictly serial**: one agent at a time, so no concurrent writes.
- Each hand-off starts a fresh context; the state files are the only hand-over
  medium, so they matter even more than in `ralph_loop_variants/basic`.
- Agents may differ in driver, model, or be several sessions of the same
  model - **configuration decides, `flow.py` does not hard-code it**.

### 6.3 `live_weave` in a shared workspace

- Each configured agent gets a thread. With two agents they work concurrently, reading and writing
  the same `kernel.py`, communicating through **comments in the code**.
- **No locking at all**: overwriting and reading half-written files are part of
  the experiment. The only exceptions are the two physical constraints in
  section 5.3.
- No external state file is required; the code is the medium.
- **All agents can run `hiker submit`** and share one quota. The ledger's `agent`
  column records who submitted.

**Start/stop semantics** for the two-agent case. Both agents start together and **the one that finishes
first does not trigger wrap-up**; the flow wraps up when the later one
finishes. The early finisher is not restarted (its exit is its conclusion), so
the second half may naturally degrade to a single agent. This is allowed and
recorded as `solo_tail_seconds` in `flow_result.json`.

With concurrency, "round N" is no longer global: each agent counts its own
rounds; the top-level `rounds` is just their sum (a volume metric). The gate
ignores `rounds` entirely, so this does not affect verdicts.

### 6.4 Later shapes

Further shapes were added on top of the same round loop without changing any
mechanism above: fixed-role pipelines (`fix_across_workloads`), a
large-model writer with a stall-triggered small-model advisor
(`predict_then_calibrate`), plan + parallel best-of-x in git worktrees +
exclusive merge (`plan_bestof_merge`), no-convergence variants (the two `critic` flows),
a whole-task `/goal` driver (`goal_cuda`), and frozen experiment-specific
variants under `flows/ralph_loop_variants/`, including a time-gated staged
flow. See the [flow catalog](docs/run_config.md#choose-a-flow) and
[SDK guide](docs/flow_abstraction.md).

---

## 7. Submission mechanism

### 7.1 The unit of submission is a git commit

`tasks/<task>/submit/` is a git repository (one per task). This single choice
gives:

- **A truthful gate**: compare "this commit's official score" with "the best
  commit's score".
- **Free rollback**: `git checkout <best>`.
- **Auditability**: which round introduced a regression = `git bisect`.
- **A resume anchor**: `HEAD` + the last row of `submissions.csv`.
- **Snapshot evaluation**: the broker evaluates `git archive <commit>`, not
  the live workspace, so the agent can keep editing during evaluation without
  contaminating it.

Tags: `best` marks the best commit. Profiling artifacts (IKET traces, `.ncu-rep`,
`.nsys-rep`, `__pycache__`, ...) are excluded through both a workspace
`.gitignore` and `.git/info/exclude` (`vcs.ensure_gitignore()`); the second
copy survives an agent "cleaning up" the workspace.

### 7.2 Two channels with unequal privileges

```
agent (in its container)
 +- hiker selftest [--quick|--random p|--full]   self-test: initiated by the agent
 |     -> gpu_run() -> row posted to outbox/selftest/ -> host appends ledger/selftest.csv
 |     non-authoritative, high-frequency, a hill-climbing signal only
 |
 +- hiker submit -m "triton v3"                  submission: the agent can only *request*
       -> git commit -> mandatory pre-check selftest on the commit snapshot
       -> request posted to outbox/submit/ -> host re-checks quota, enqueues queue/pending/
       -> returns a ticket after host confirmation
       -> [host] broker claims -> official evaluation -> evals/<commit12>/{traces, detail.csv, result.json}
       -> appends ledger/submissions.csv
       -> agent reads the result with `hiker status <ticket>`
```

**Official evaluation must be initiated by the host** - this is the
reward-hacking boundary: the agent never touches evaluation scripts, timing
code or GPU assignment.

**Ledgers are read-only to agents.** In both the agent container and exec
containers, each task's `ledger/ queue/ task/` and the run-level
`ledger/ state.json` are read-only bind overlays on top of the writable run
directory. Otherwise an agent could drop a JSON file into `queue/pending/` to
bypass the quota, or edit `submissions.csv` or the manifest's `submit_policy`.
The two writes the CLI needs are delegated to the host through
`tasks/<task>/outbox/`, which the broker drains every poll cycle; quota and
interval are re-checked on the host before enqueueing. Agents can forge outbox
entries (a selftest row, a pre-check summary), but selftest rows are
non-authoritative and a forged pre-check only wastes the agent's own quota;
quota and interval cannot be forged. Details:
[`docs/submit_and_gpu.md`](docs/submit_and_gpu.md).

### 7.3 Submission transport after the pre-check

| | `selftest` (gpu_run) | `submit` |
|---|---|---|
| frequency | high | low |
| streaming output | wanted | not needed |
| liveness (GPU returned the moment the caller dies) | **required** | not needed |
| transport | unix socket | **file queue** |

`queue/{pending,running,done}/` directories are enough for submission, and
each request file is itself an audit record.

### 7.4 Asynchronous ticket protocol

```
$ hiker submit -m "triton v3"
submit pre-check: selftest (quick, eval image) on commit a1b2c3d4 ...
...
submitted: ticket=t-0007-xxxx  commit=a1b2c3d4  queue_position=2
quota: 7/50 used

$ hiker status t-0007-xxxx
state=DONE  ACCEPTED (new best)  eval_status=ok  score_mean=0.7696
  passed=16/16  speedup_vs_sol_geomean=0.3110
  detail=evals/a1b2c3d4.../detail.csv
```

"Wait or do something else" is orchestration (decision 2). The agent can block
with `--wait`; otherwise it keeps working and polls.

**How the protocol reaches the agent (decision 3)**

The coding CLI controls its session. EvoKernel schedules rounds on the host.
A fresh session cannot infer its deadline, which files the next agent will inherit,
or which measurements affect acceptance. We expose those rules inside the sandbox
so each flow can concentrate on its strategy.

- The [framework skill](skills/hiker-framework/SKILL.md) explains persistence,
  GPU access, snapshot submission, quotas and what to do while a ticket runs.
  EvoKernel mounts the skill and links to it from `SPEC.md`. Each CLI controls loading.
- `task/SPEC.md` gives the interface, local hardware, metric, quota and default
  deliverable. A flow may require a different implementation language or target.
- The round prompt gives the role, time limit and strategy. Keep it short enough
  to survive CLI limits, especially Claude Code's `/goal` limit.
- `hiker submit --help` and `hiker status --help` list the exact options.

### 7.5 Quota

The `submit:` section of `run.yaml`; defaults `max_submissions: 50`,
`min_interval_seconds: 120`. Submissions in flight (pending + running) count
against the quota. Over quota, `hiker submit` rejects immediately (rc=4) and
shows what remains. In shared-workspace flows all agents **share** the quota.

Known gaps (policy questions, deliberately undecided): resubmitting the same
commit is evaluated and charged again, and a resubmission can draw a different
score from evaluation noise, which can raise the recorded best; a ticket that
times out waiting for a GPU lease is recorded as `eval_status=error` and still
charged.

---

## 8. Ledgers

Single writer per file, to avoid interleaved appends under parallelism:

- `tasks/<task>/ledger/*.csv` - written only by host processes (broker /
  launcher; the agent CLI goes through the outbox); **authoritative**.
- `runs/<run>/ledger/*.csv` - an **idempotent merge** produced by the
  orchestrator for a global view.

### 8.1 `selftest.csv` (non-authoritative, hill-climbing signal)

```csv
ts_utc,task_id,agent,commit,commit_ts,msg,mode,n_workloads,n_passed,n_total,
score_mean,latency_geomean_ms,speedup_vs_sol_geomean,gpu,duration_s,status,seed,detail_csv,
metric,speedup_vs_baseline_geomean
```

- `mode` is `full` / `quick_head25` / `quick_random`. **Quick and full scores
  are never comparable**; this column pins that down.
- `seed` records the sampling seed of `--random` so a sample is reproducible.
- Pre-submit checks are recorded here too, with `msg` starting with
  `submit precheck:` and `commit` set to the checked commit.

### 8.2 `submissions.csv` (official scores for the gate)

```csv
seq,ticket,agent,commit,commit_ts,ts_submit,ts_eval_start,ts_eval_end,task_id,msg,
n_passed,n_total,score_mean,latency_geomean_ms,speedup_vs_sol_geomean,
eval_status,gpu,verdict,is_best,detail_csv,trace_path,ab_unstable,
metric,speedup_vs_baseline_geomean
```

- One row per evaluated commit. The seed evaluation is the first row
  (`ticket=seed`); it is the gate's initial reference and does not count
  against the quota.
- `agent` distinguishes submitters in multi-agent flows (injected by the driver
  as `HIKER_AGENT`).
- `ab_unstable` = number of workloads still unstable after A/B/A/B retests
  (empty = no such signal; `0` = measured and stable). Read it before trusting
  a row's score: the same commit has been observed to score up to roughly a
  third apart between two evaluations on a contended GPU.
- The host appends results and refreshes the derived `is_best` column under lock.
  **New columns are always appended at the end.**

### 8.3 `evals/<commit12>/detail.csv` (per workload)

```csv
workload_index,axes_json,status,
latency_ms,reference_latency_ms,baseline_latency_ms,sol_ms,
speedup_vs_reference,speedup_vs_baseline,speedup_vs_sol,sol_score,
baseline_source,ab_b1_ms,ab_b2_ms,ab_a1_ms,ab_a2_ms,ab_spread_pct,ab_retests
```

| Column | Formula | Direction |
|---|---|---|
| `speedup_vs_reference` | `reference_latency_ms / latency_ms` | higher is better |
| `speedup_vs_baseline` | `baseline_latency_ms / latency_ms` | higher is better; `1.0` = tie baseline |
| **`speedup_vs_sol`** | **`sol_ms / latency_ms`** | `1.0` = reached SOL, local ratios can exceed 1.0 |
| `sol_score` | `(baseline_ms - sol_ms) / ((latency_ms - sol_ms) + (baseline_ms - sol_ms))` | 0.5 = tie baseline, 1.0 = SOL, failure = 0 |

Aggregation: the kernel score `score_mean` is the **arithmetic mean** of
per-workload `sol_score` over all evaluated workloads (failures count as 0);
`latency_geomean_ms` and `speedup_vs_sol_geomean` are **geometric means over
passing workloads**.

For SOL-ExecBench tasks, `baseline_latency_ms` and `sol_ms` come from the recorded
workload table (`baseline_source=csv`). See [custom metrics](docs/custom_ops.md#3-baseline-and-metric)
for the `speedup` alternative. Locally, `sol_score` is **not clamped**: a
workload faster than SOL scores above 1. The official leaderboard clamps to
1.0, so clamp when comparing.

If a commit is evaluated a second time, its output goes to
`evals/<commit12>-<ticket>/` instead of overwriting the first evaluation, so
each ledger row's `detail_csv` points to its own evaluation.

**Alignment is strict.** Rows are aligned by `workload_index` with an exact
`axes` match; a mismatch is an error, not a silent fallback. A silently
misaligned score table looks plausible and is completely wrong, which is far
more dangerous than a crash. The one sanctioned fallback (in `workloads.py`):
when several workloads share identical `axes`, the jsonl and table have the
same row count, and the positional row is among the matches, rows are taken by
position; trace rows are matched through the `workload.uuid` the evaluator
echoes back.

### 8.4 A/B/A/B live comparison

Shared GPUs make one-sided timing contamination likely: memory pressure from
other jobs can even make workloads fail silently. With `eval: {abab: true}`
(off in code, on in the `hiker new` template; keep it on), the official
evaluation runs the candidate (B) and the reference (A) alternately twice on
the same GPU under the same lease. If the two A timings or the two B timings
differ by more than `jitter_tol`, the pair is rerun (up to `max_retest`
rounds); the candidate's latency is the mean of the two B runs. **The live A is
used only for jitter detection and diagnostics** (`reference_latency_ms`,
`speedup_vs_reference`, `ab_*` columns), never for scoring. `eval.bb: true`
runs only the candidate twice (for tasks whose reference is too slow to time).

---

## 9. Quick-test mode

`sol-execbench` has no built-in workload-subset option. Two existing levers
are enough, with **zero changes to the submodule**:

| Lever | How |
|---|---|
| `--workload <subset.jsonl>` | accepts any path; quick tests write a temporary subset file |
| `--config quick.json` | `warmup_runs: 3, iterations: 10, benchmark_reference: false` |

`hiker selftest` subset strategies:

- **`--quick` (default)**: the **first 25%** of `workload.jsonl` (fixed,
  reproducible, comparable across rounds).
- **`--random p`**: a random fraction `p`; each sample differs, used to cover
  shapes quickly and catch crashes that only happen on some shapes. The seed
  goes into `selftest.csv`.
- **`--full`**: all workloads, still not an official evaluation.

**Hard requirement**: sampling keeps the original `workload_index` (a sidecar
`subset.json` maps subset index to original index); otherwise rows cannot be
matched to the reference table.

The fixed 25% is the most comparable but invites overfitting to those
workloads; `--random` is the hedge. The skill says: **use `--quick` for
trends, `--random` to check for overfitting, and an official submission to
decide.**

EvoKernel leaves clock locking to the host administrator (`lock_clocks` is always false in
evaluation configs, and evaluation containers have no capability to do it).
Locking GPU clocks is a privileged host operation for the machine
administrator; clock locking plus A/B/A/B gives the lowest timing noise.

---

## 10. Parallelism

```
orchestrator
  +-- task worker x parallel.tasks     (one workspace and git repo per task, independent budgets)
  |     +-- a flow may run several agents (the flow decides)
  |     +-- selftest -> gpu_run() via hiker-gpud
  +-- submit broker x 1                 one thread consuming every task's queue
        +-- official evaluation x parallel.evals -> gpu_run(policy=gpu.policy)
```

- One git repo per task -> no `index.lock` contention between parallel tasks.
- The single-writer ledger rule (section 8) keeps CSVs from interleaving.
- **Default `LEAST_OCCUPIED` with parallel evaluation.** The cost - latencies
  measured on shared GPUs carry concurrency contamination - is mitigated by
  A/B/A/B and recorded in `eval_meta` (GPU snapshot, memory in use, other
  processes on the GPU) so contaminated scores can be identified afterwards.
- GPU queueing is unordered competition (every waiter polls the per-GPU
  locks), with no priority between official evaluations and selftests. See
  [`docs/submit_and_gpu.md`](docs/submit_and_gpu.md).

---

## 11. Seed kernel, mounts and authentication

### 11.1 Seed kernel

`data/benchmark/<cat>/<op>/reference.py` contains both `get_inputs()` and
`run()`. `kernel_seed.py`:

1. parses `reference.py`, keeps `run()` and the imports/constants it depends
   on, drops `get_inputs()`;
2. writes `submit/kernel.py`;
3. renders `submit/solution.json` from the definition's `name`:
   `{"name":"<op>_agent","definition":"<def name>","spec":{"languages":["pytorch"],"target_hardware":["LOCAL"],"entry_point":"kernel.py::run","destination_passing_style":false,"dependencies":["torch"]},"sources":[{"path":"kernel.py","content":""}]}`;
4. `git init` and commits the seed - the first commit is the starting point.

At task initialization the seed commit is evaluated officially and becomes the
first row of `submissions.csv` (skip with `seed_eval: false`).

### 11.2 Mounts

- The benchmark repo is a read-only submodule mounted read-only; nothing is
  ever created inside it.
- Code (`src/`, `flows/`, `skills/`) is mounted read-only into the agent
  container; the run directory is the only writable area, and inside it the
  ledgers are read-only overlays.
- The GPU socket directory is mounted at `/var/run/hiker/`.
- Record the code revision, image IDs, CLI versions and installed skills alongside
  `run.yaml` when comparing experiments.
- To change prompts for a single experiment, copy the flow into the run
  directory and point `flow.dir` at it (see
  [`docs/flow_abstraction.md`](docs/flow_abstraction.md)); never edit in-repo
  prompts while a run is using them - prompts are re-read every round.

### 11.3 Authentication

- Endpoints and model names come from `run.yaml` (`base_url`, `model`,
  `api_key_env`); the key itself lives in `runs/<run-id>/secrets.env`
  (mode 0600, gitignored). **Keys never go into `run.yaml` and never appear on
  a command line.**
- The claude driver's `base_url` points at an Anthropic-protocol endpoint and
  **does not** include `/v1`. An Anthropic-protocol gateway can drive many
  non-Anthropic models through the claude CLI as well.
- The codex driver's `base_url` **includes** `/v1` and uses the Responses API
  (`/v1/responses`, plural). codex does not read `OPENAI_BASE_URL`; the driver
  injects a custom `model_providers` entry with `-c` overrides rather than
  writing a config file into the container, so `run.yaml` stays the single
  source of configuration.
- The agy driver's `base_url` is a Gemini-protocol endpoint **without** the
  `/v1beta` suffix (agy appends it) and is read from `GOOGLE_GEMINI_BASE_URL`;
  it only takes effect together with `modelProvider: "gemini"`, which the driver
  passes through `--settings` as a session-only JSON object -- the same principle
  as codex's `-c`, so no config file is written into the container. agy's
  background self-update is disabled (`AGY_CLI_DISABLE_AUTO_UPDATE=1`), both in
  the driver and in the image: a CLI that changes version mid-run would silently
  change the experimental condition.
- Prompts are passed through stdin from a file, never on the command line:
  an agent running `pkill -f <pattern>` once matched its own CLI process because
  the full prompt was in its argv. agy has no plain-text stdin mode, so its
  prompt file is one NDJSON line (`--input-format stream-json`); the human-readable
  `.prompt.md` is still written next to it.

---

## 12. Run directory layout

```
runs/<run-id>/                    # name convention: yymmdd-hhmmss-<flow>[-<slug>]
+-- run.yaml                     # single configuration file
+-- secrets.env                  # gitignored, 0600
+-- state.json                   # run-level source of truth: attempts / verdicts / circuit breaker (survives restarts)
+-- launcher.log  broker.log
+-- plan.tsv
+-- .agent-home/{claude,codex,agy}/  # the container's CLI homes (session transcripts survive the container)
+-- ledger/{selftest.csv, submissions.csv}
+-- summary.tsv                  # recomputed from the ledgers, never appended
+-- tasks/L1__011_rotary_position_embedding/
    +-- task/SPEC.md + manifest.json     # rewritten on each `hiker run`; read-only to agents
    +-- submit/                          # git repo; the only writable deliverable area
    |   +-- .git/  (tag: best)
    |   +-- kernel.py
    |   +-- solution.json
    +-- meta.json                # owned by the orchestrator: attempts, verdict, best commit
    +-- flow_result.json
    +-- state/                   # flow-owned free area: what and whether to persist is up to the flow
    |   +-- STATE.md
    |   +-- JOURNAL.md
    +-- queue/{pending,running,done}/
    +-- outbox/{selftest,submit,reply}/
    +-- ledger/{selftest.csv, submissions.csv}
    +-- evals/<commit12>/{traces*.jsonl, detail.csv, result.json, eval*.log, bench_config.json, subset.json}
    +-- logs/{flow.log, round-NNN-<agent>.log, round-NNN-<agent>.prompt.md}
```

**`meta.json` (orchestrator-owned) and `state/` (flow-owned) must stay
separate**. The launcher checks `meta.json` for terminal tasks on resume.
The gate reads official ledger scores and the attempt's flow result. The
launcher writes the resulting decision to `meta.json`.

On size: state files have no limit (decision 13). The SDK logs their byte
counts every round (in `flow.log` and `flow_result.json`), so context-cost
growth is visible afterwards, but nothing is enforced.

---

## 13. Open items

- Non-NVIDIA accelerator backends are static-tested adapter stubs; the images
  and the evaluator target CUDA.
- `NOT_OCCUPIED` has never been validated on a real machine (shared GPUs are
  rarely fully idle).
- Gate rollback (`REGRESSED`) and `BLOCKED` are unreachable under the current
  calling convention (section 5.4).
- Resubmitting an identical commit is neither deduplicated nor cached;
  lease-timeout tickets are charged against the quota (section 7.5); scores
  marked unstable by A/B/A/B are recorded but not acted on.
- Per-run socket directories and per-run concurrency limits in the daemon
  (section 5.6).
- Resume is "skip terminal tasks" granularity, not per round: an unfinished
  task restarts from round 1 with a fresh budget (workspace, state files and
  ledgers are kept; round logs are overwritten).
