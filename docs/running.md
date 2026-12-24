# Running EvoKernel

[First run](../README.md#first-run) walks through one task. This guide covers
host setup, monitoring, recovery and interpreting results.

## Requirements

- A Linux host with Docker, Buildx, the NVIDIA Container Toolkit and NVIDIA GPUs. Other accelerators
  have adapter stubs only, see [Hardware backends](hardware_backends.md).
- Python 3.9 or newer and Git. The commands below use [`uv`](https://docs.astral.sh/uv/getting-started/installation/).
  You can also use pip in a virtual environment. EvoKernel itself depends only on PyYAML.
- Roughly 40 GB for the images (the SOL-ExecBench base alone is about 30 GB) plus
  several GB for data and space for logs and profiler output. Observed Codex runs
  used about 210 MB extra for a plugin catalog in the private `.agent-home/codex/`.
- An API key for the model provider your agents use (Anthropic-compatible for `claude`,
  OpenAI-compatible for `codex`, Gemini-compatible for `agy`).

## Install the repository

```bash
git clone --recurse-submodules https://github.com/infinigence/EvoInf-EvoKernel.git
cd EvoInf-EvoKernel
uv sync --no-dev
source .venv/bin/activate
uv pip install datasets huggingface-hub
```

For an existing checkout, `git submodule update --init` populates the benchmark
and recommended skills. To install only the benchmark, use
`git submodule update --init bench_repo` after a plain clone.
If using pip in an activated virtual environment, install with
`python -m pip install -e . datasets huggingface-hub`. Add the `viz` extra for plotting.

The benchmark is **pinned on purpose**: scores are only comparable within one benchmark
version. Bumping it is an explicit commit (`cd bench_repo && git checkout <commit>`, then
`git add bench_repo` in the outer repo). The pre-recorded baselines in
`data/sol_execbench_workloads.csv` and the timing config `data/bench_config.json` belong to
that version too; check them whenever you bump the submodule.

## Skills

The in-repo [framework skill](../skills/hiker-framework/SKILL.md) explains how EvoKernel
schedules a sandbox session. These external submodules provide optional tools.

| Recommended skill | Path | What it is |
|---|---|---|
| KernelWiki | `skills/KernelWiki/` | kernel optimization knowledge base |
| iket-profiling-skill | `skills/iket-profiling-skill/` | in-kernel timeline profiling for CuTe DSL kernels |
| ncu-report-skill | `skills/ncu-report-skill/` | Nsight Compute methodology |

EvoKernel discovers `skills/<name>/SKILL.md` at workspace creation. Every installed skill
is mounted read-only for Claude Code, Codex and Antigravity. Clone an additional
skill under `skills/` before the next run. Record skill revisions when comparing flows.
Some experimental prompts assume specific external skills are present.

## Shared memory

`memory_sharing` controls Claude Code's auto-memory. It leaves the flow's
per-task handoff files in `state/` and the memory settings of Codex and agy unchanged.

- **Off (default).** Claude Code keeps per-task memory under the run's
  `.agent-home/claude/projects/`. EvoKernel masks any existing repo-root
  `shared-memory/` directory inside the sandbox. No setup is required.
- **On.** All Claude Code sessions in this run and other opted-in runs from the
  same checkout read and write the same host directory. Notes survive container
  removal and can influence later tasks. Leave sharing off for independent trials.

### Enable and verify sharing

1. From the repository root, create the gitignored directory and add the notes
   you want to share. This example starts a new index only if one does not exist.

   ```bash
   mkdir -p shared-memory
   if [ ! -e shared-memory/MEMORY.md ]; then
       printf '%s\n' '# Shared kernel optimization notes' > shared-memory/MEMORY.md
   fi
   ```

   EvoKernel refuses to create the workspace container if the directory is missing
   or empty. `MEMORY.md` is a suggested starting point.
2. Set the top-level key in the run's `run.yaml`, alongside `select` and `flow`.

   ```yaml
   memory_sharing: on
   ```

3. Start the run and look for `shared memory (memory_sharing) on` in
   `launcher.log`. EvoKernel mounts the directory read-write at
   `/root/.claude/shared-memory` and sets `autoMemoryDirectory` in the run's
   `.agent-home/claude/settings.json` to that path.

Concurrent writers share the directory without locking. Review the notes and
check for files missing from the index after a run. Setting `memory_sharing: off`
on the next launch leaves the host files intact.

## Download data and build

```bash
(cd bench_repo && bash scripts/download_data.sh)
ls bench_repo/data/benchmark
ls bench_repo/data/flashinfer-trace
bash infra/build.sh
```

The script has no `set -e` and can exit 0 after a partial failure, so check the result. The
data lands in `bench_repo/data/`, which upstream gitignores, so the submodule stays clean.
Do not `git clean -xdf` inside `bench_repo`. If the benchmark tree lives elsewhere, point
`HIKER_BENCH_REPO` at it, and set the **same** value for both `hiker run` and `hiker-gpud`
(otherwise agent selftests are rejected as out-of-bounds mounts, rc=126).

Check for L1, L2, Quant and FlashInfer-Bench and inspect the trace directory.
See [image selection](images.md#select-the-images) before launching. Use the same
image settings and `HIKER_GPU_LEASE_DIR` in both shells.

## Start the GPU daemon

```bash
mkdir -p runs
setsid nohup hiker-gpud --socket /tmp/hiker-gpu/gpu.sock --allow "$PWD/runs" --gpus 0 \
    > /tmp/hiker-gpud.log 2>&1 &
```

- `--allow` (required, repeatable) is the root under which request working directories and
  output paths must lie. Only the requesting task's directory is ever mounted.
- `--gpus` restricts which GPUs the daemon hands out (comma-separated list, ranges like `0-3`
  are rejected). Omit it for all GPUs. It governs agent-side requests (selftest, submit pre-check,
  gpu-run). The launcher's own seed and official evaluations do **not** go through the daemon
  and are restricted separately by `gpu.gpus` in `run.yaml`. Configure both.
- The socket directory must match the directory mounted in the agent container
  (`HIKER_GPU_SOCK_DIR`, default `/tmp/hiker-gpu`). The daemon writes `daemon.log`
  beside its socket. The command above also captures stdout and stderr in
  `/tmp/hiker-gpud.log`. The [foreground example](../README.md#first-run)
  uses the same socket and leaves stdout in the terminal.
- The daemon is long-running and reads images and code at startup: **restart it after
  rebuilding images or changing `src/hiker/gpu_runner/`**. Its startup log prints the GPU range
  and the `eval_image=... agent_image=...` it will use.
- GPU leases are `flock`s in a machine-wide directory (`HIKER_GPU_LEASE_DIR`, default
  `/tmp/hiker-gpu-leases`). Other users' daemons on the same machine contend for the same GPUs.

## Optional host setup

- **Proxy-only hosts.** If the host reaches the internet only through a local proxy, make it
  reachable from the docker bridge (e.g. a `socat` forward bound to the docker0 address) and
  set `HIKER_AGENT_PROXY=http://<bridge-ip>:<port>` before `hiker run`; the launcher injects
  it into the agent container as `HTTP(S)_PROXY`. The agent container stays on the bridge
  network on purpose (host networking would expose every loopback service to the agent).
- **Clock locking.** The benchmark authors measured the baselines on SM100 GPUs with clocks
  locked at 1500 MHz. Clock locking is a privileged host operation
  (`nvidia-smi -lgc`) for the machine administrator. Locks do not survive a reboot or driver
  reload and losing them raises no error, scores just drift. `bash tools/check_clocks.sh`
  checks them (`--fix` re-locks; `HIKER_LOCK_MHZ` sets the target).

## Create and start a run

```bash
hiker new ralph_loop_variants/basic --slug first-l1
```

`hiker new` creates `runs/<run-id>/` with a `run.yaml` template and a `secrets.env` (mode
0600). Run directories follow `yymmdd-hhmmss-{flow}[-{slug}]`; the slug is a human-readable
summary (letters, digits, `. _ -`, starts with a letter or digit, at most 64 characters).
Nothing parses it. A misspelled flow name lists all available flows.

1. Set `DEEPSEEK_API_KEY` in `secrets.env` for the generated template. **Keys never go into
   `run.yaml`** (it gets archived and shared) **and never onto the command line.** Existing
   environment variables are not overridden by `secrets.env`.
2. Edit `run.yaml`: task selection, budget, agents and models, GPU range (see the
   [configuration guide](run_config.md)).
3. Set `RUN` to the printed path and start it in the background for long runs.

   ```bash
   setsid nohup hiker run "$RUN" > "$RUN/stdout.log" 2>&1 &
   ```

   The launcher materializes the tasks, creates the run's agent container
   (`hiker-run-<first 12 hex of sha1(run dir)>`), evaluates the seed kernel, then runs the
   flows. You never start the agent container by hand (for debugging:
   `bash infra/container.sh <run-id> create`).

## Monitor a run

```bash
tail -f "$RUN/launcher.log"
tail -f "$RUN"/tasks/*/logs/flow.log
tail -f "$RUN/broker.log"
```

The launcher reports task selection, seeds, containers and verdicts. Each flow
logs round starts, completion and state sizes. The broker records official
evaluations. All three also write to stdout. For `kind=apifail`, check the driver
log and [exit codes](return_code.md) before attributing the problem to the model.

## Stop or resume

Send SIGINT (Ctrl-C) or SIGTERM to `hiker run`. The launcher attempts to remove the
workspace container, stop the broker and merge the ledgers before exiting with 130.
The GPU daemon stays up. After an exception, run `hiker report "$RUN"` to refresh
the merged ledgers. A hard kill can leave the workspace running. Only after
confirming the launcher is gone, remove the leftover container for that run.

```bash
docker rm -f "$(bash infra/container.sh "$(basename "$RUN")" name)"
```

Never rename a live run. The container name depends on the resolved directory path.

Running `hiker run "$RUN"` again skips tasks with a terminal verdict in `meta.json`
(normally `ACCEPTED` or `ACCEPTED_CONVERGED`). Other tasks get a fresh budget and
start at round 001 with their existing workspace, state and ledgers. Save their
`logs/` directories first if you need the original round logs. After a circuit
breaker abort, fix the cause and clear `aborted` in `state.json` before resuming.
Use a new run directory to start clean.

## Interpret scores

```bash
hiker report "$RUN"
cat "$RUN/summary.tsv"
```

The report merges task ledgers and prints a scorecard. Despite its name,
`summary.tsv` uses commas. Its submission count includes the seed when present.
`hiker init "$RUN"` materializes tasks. `hiker gpus` lists GPU usage.
`hiker eval --task-dir <task> [--abab]` evaluates the current workspace manually
without adding an official submission or changing the gate's decision.

For SOL-ExecBench, the per-workload score uses three latencies.

```
sol_score = (baseline - sol) / ((ours - sol) + (baseline - sol))
```

0.5 = on par with the baseline, 1.0 = speed of light, a failed workload = 0. A task's
`score_mean` is the mean over all workloads.

- **The baseline is the benchmark's pre-recorded value** (`data/sol_execbench_workloads.csv`,
  measured on SM100 GPUs with locked clocks). It is the only yardstick
  comparable to the official leaderboard. It is **not** the task's torch reference: the
  baseline is an optimized, unpublished implementation, while the reference is merely the
  agent's starting point. Even on the same hardware the live reference does not equal the
  baseline; never substitute a live reference timing for it.
- **A/B/A/B** (`eval.abab: true`): each official evaluation runs twice back to back on the same
  GPU under the same lease (candidate B, reference A, B, A). If the two A's or the two B's
  differ by more than `jitter_tol`, the pair is retested (up to `max_retest` rounds); the
  candidate time is the mean of the B's. The live A is used **only** for jitter detection and
  diagnostics (`reference_latency_ms`, `speedup_vs_reference`, `ab_*` columns), never for
  scoring. Retests can flag jitter, but persistent contention can still affect scores. With `eval.abab` enabled, `eval.bb` skips the live
  reference entirely.
- **Local scores are not capped at 1.0.** A candidate faster than SOL on some workload scores
  above 1 locally; the official leaderboard caps at 1.0. Clamp per workload before comparing.
- Evaluation timing settings (warmup, iterations, seed) are in `data/bench_config.json`;
  each evaluation directory keeps a copy of the config it used.

### Gate verdicts

The gate compares the best official score with the best before this attempt,
including the seed if it was scored.

| Verdict | Condition |
|---|---|
| `ACCEPTED` | First scored result or improvement greater than `gate.eps` |
| `ACCEPTED_CONVERGED` | Flat score and the flow declared convergence |
| `RETRY` | Flat score with another exit reason |
| `EVAL_FAILED` | Ledger rows exist but none has a score |
| `DEAD` | No ledger rows. Counts toward the circuit breaker |

See [the gate contract](../DESIGN.md#54-gate-contract) for the reserved verdicts.

The same commit can score differently on a busy machine. Check `ab_unstable` and
the per-workload details before claiming improvement. For [custom ops](custom_ops.md),
check `metric` first. A speedup score of 1.0 ties the baseline.

## Run directory layout

```
runs/<run-id>/
  run.yaml  secrets.env  plan.tsv
  summary.tsv            final report card, one row per task (comma-separated)
  launcher.log           launcher timeline (selection, seed, container, verdicts, summary)
  broker.log             official evaluation stream
  state.json             attempts / verdicts / circuit breaker; survives restarts
  ledger/                run-level merged ledgers
  .agent-home/           the container's claude / codex / agy homes (session transcripts survive the container)
  tasks/<category>__<task>/
    meta.json            verdict, reason, best score / commit, exit reason, wall time
    flow_result.json     flow report: rounds, per-agent stats, exit reason
    task/SPEC.md         brief + manifest.json (read-only to agents)
    submit/              the agent's git repo; tag `best` = best official commit
    state/               STATE.md (cross-round memory), JOURNAL.md (one entry per round)
    logs/                flow.log, round-NNN-<agent>.log (+ .prompt.md)
    ledger/              submissions.csv (authoritative), selftest.csv
    queue/               pending / running / done tickets
    outbox/              agent -> host requests (should be empty most of the time)
    evals/<commit12>/    result.json, detail.csv, traces*.jsonl, eval*.log, bench_config.json, subset.json
    evals/selftest-<ts>/ recent selftests (last 8 kept; HIKER_SELFTEST_RETAIN overrides)
```

A commit evaluated a second time goes to `evals/<commit12>-<ticket>/`, so both results are kept.

| You want to know | Look at |
|---|---|
| final results | `summary.tsv` |
| why a task got its verdict | `tasks/<task>/meta.json` (`reason`) |
| the best kernel | From the run directory, inspect `git -C tasks/<task>/submit show best:solution.json` for the entry point |
| how the score evolved | `tasks/<task>/ledger/submissions.csv`; check the `commit` column (re-submitting the same commit re-rolls noise) and `ab_unstable` (workloads still unstable after retests; empty = no A/B/A/B signal, 0 = measured and stable) before trusting a score |
| why one evaluation scored low | the `detail_csv` of that ledger row: find the non-`PASSED` rows |
| what an agent did in a round | `tasks/<task>/logs/round-NNN-<agent>.log` (codex: plain text; claude: NDJSON stream, final answer in the last `type=result` event; agy: NDJSON stream keyed `event`, final answer in the last `event=result`) |
| per-agent contribution | `flow_result.json` `per_agent` and the ledger's `agent` column |
| what went wrong during the run | `grep kind=apifail tasks/*/logs/flow.log`; `grep -E 'ABORT|launcher error' launcher.log`; `grep -E 'broker error|status=error' broker.log` |
| what an exit code means | [`docs/return_code.md`](return_code.md) |

## Tooling

Run the plotting tools from the repository root in the activated environment.
Set `RUN` to the run directory printed by `hiker new`. Both tools use Matplotlib,
which you can install with `uv pip install -e '.[viz]'` or `python -m pip install -e '.[viz]'`.

### Plot a task's progress

[`step_curve`](../.claude/skills/step_curve/SKILL.md) reads official scores from the
task ledger and token counts from Claude Code and Codex transcripts in `.agent-home/`.
It matches each model to the host in its `base_url` using [api_price.json](../.claude/skills/step_curve/api_price.json).
Estimates use USD per million tokens, DeepSeek peak rates and the five-minute Kimi
cache write rate. Check the rates for your provider before comparing costs.

```bash
python .claude/skills/step_curve/step_curve.py "$RUN" \
  --prices .claude/skills/step_curve/api_price.json
```

The tool writes `tasks/<task>/vis/step_curve.pdf` under the run directory. The
[Flame Chase example](../assets/img/step_curve.png) shows each improvement in
speedup vs. SOL and SOL score alongside wall time, output tokens and estimated cost.
The pie chart breaks down cost by agent. [Open the PDF](../assets/img/step_curve.pdf).

### Monitor GPU requests

[`gpu_queue`](../.claude/skills/gpu_queue/SKILL.md) combines daemon requests with
the host's seed and official evaluations. Pass `--run` once for each run sharing
the GPUs so the chart includes those host evaluations. Use the log beside the
socket for either the foreground or background launch command.

```bash
python .claude/skills/gpu_queue/gpu_queue.py \
  --log /tmp/hiker-gpu/daemon.log --run "$RUN"
```

Rerun the command to refresh the report. By default the tool compares the last two
hours with the preceding two hours. The [eight-GPU example](../assets/img/gpu_queue.png)
shows peak requests in flight and 90th-percentile wait times. The
[full PDF](../assets/img/gpu_queue.pdf) also shows GPU grants, new requests,
lease timeouts, per-request occupancy and the fraction of time GPUs were busy.

### Review a flow

Use the [flow review checklist](../.claude/agents/flow-critic.md) before changing
a shared prompt, launching an experiment or interpreting a completed run.
It covers scheduling, the instructions agents receive and the evidence in the
run directory. The `flow-critic` agent performs a read-only review.

### Other tools

Scripts in `tools/`:

| Script | Purpose |
|---|---|
| `check_clocks.sh` | check GPU clock locks; `--fix` re-locks, `--fix --allow-reset` resets idle GPUs whose re-lock fails |
| `hold_gpu.py <gpu> [--relock]` | hold a broken GPU's lease so no evaluation picks it, release when it recovers; no daemon restart needed |
| `stage_fork.py` | fork runs at stage-switch checkpoints of the staged lowering flows (`watch` / `fork`) |
| `smoke_agent.sh` | fake agent for the `script` driver: exercises flow -> git -> queue -> broker -> gate without a model |
| `smoke_flow.py` | GPU-free smoke test of the scheduling logic of the role-based flows |
| `coverage_gate.py` | coverage gate used by the pre-commit hooks |
