<h1 align="center">
  <img src="assets/img/EvoKernel.svg" alt="EvoInf · EvoKernel" width="320">
</h1>

<p align="center">
  <a href="#first-run"><img src="https://img.shields.io/badge/Python-3.9%2B-316A9A?style=flat-square&amp;labelColor=29263D&amp;logo=python&amp;logoColor=white" alt="Python 3.9+"></a>
  <a href="docs/images.md"><img src="https://img.shields.io/badge/Docker-Buildx-1769C2?style=flat-square&amp;labelColor=29263D&amp;logo=docker&amp;logoColor=white" alt="Docker Buildx"></a>
  <a href="https://research.nvidia.com/benchmarks/sol-execbench"><img src="https://img.shields.io/badge/Benchmark-SOL--ExecBench-76B900?style=flat-square&amp;labelColor=000000&amp;logo=nvidia&amp;logoColor=76B900" alt="Benchmark: SOL-ExecBench"></a>
  <a href="LICENSE"><img src="https://img.shields.io/badge/License-Apache%202.0-6945AD?style=flat-square&amp;labelColor=29263D&amp;logo=data%3Aimage%2Fsvg%2Bxml%3Bbase64%2CPHN2ZyB4bWxucz0iaHR0cDovL3d3dy53My5vcmcvMjAwMC9zdmciIHZpZXdCb3g9IjAgMCAyNCAyNCI%2BPHBhdGggZmlsbD0id2hpdGUiIGQ9Ik0xMSAyaDJ2MmgxMHYyaC0zbDQgMTBjLTEgNS05IDUtMTAgMGw0LTEwaC01djE0aDV2Mkg2di0yaDVWNkg2bDQgMTBjLTEgNS05IDUtMTAgMEw0IDZIMVY0aDEwWk01IDhsLTIuNiA3aDUuMlpNMTkgOGwtMi42IDdoNS4yWiIvPjwvc3ZnPg%3D%3D" alt="Apache License 2.0"></a>
  <br>
  <a href="CONTRIBUTING.md#making-a-change"><img src="https://img.shields.io/badge/Tests-hermetic%20pytest-8BD8FF?style=flat-square&amp;labelColor=000000&amp;logo=pytest&amp;logoColor=8BD8FF" alt="Hermetic pytest suite"></a>
  <a href="CONTRIBUTING.md#commit-and-push-checks"><img src="https://img.shields.io/badge/Coverage%20gate-85%25-B9A2FF?style=flat-square&amp;labelColor=000000&amp;logo=codecov&amp;logoColor=B9A2FF" alt="Coverage threshold: 85%"></a>
  <a href="CONTRIBUTING.md#setting-up"><img src="https://img.shields.io/badge/pre--commit-enabled-FAB040?style=flat-square&amp;labelColor=000000&amp;logo=precommit&amp;logoColor=FAB040" alt="pre-commit enabled"></a>
  <a href="CONTRIBUTING.md#making-a-change"><img src="https://img.shields.io/badge/Lint-Ruff-D7FF64?style=flat-square&amp;labelColor=000000&amp;logo=ruff&amp;logoColor=D7FF64" alt="Lint with Ruff"></a>
</p>

**EvoKernel is a framework for optimizing GPU kernels with coding agents.**
It coordinates agents in an isolated workspace for each run, tests and profiles
kernels on real GPUs, and tracks the best submitted commit for each task.

Use the `hiker` CLI to choose a benchmark task or supply your own operator,
configure one or more coding agents and set a time budget for each task.

A Python **flow** decides who works next, what context they receive and when to stop.
To compare workflows, give one model two hours to optimize a kernel, then try a
two-model relay with the same task, budget and GPU pool.

[First run](#first-run) · [Run configuration](docs/run_config.md) · [Images](docs/images.md) · [Benchmark results](docs/benchmarks.md) · [Design](DESIGN.md)

## Architecture

[![EvoKernel architecture. Agents work in an isolated workspace and request GPU tests from the host. A ticket lets them keep editing while the broker scores a submitted snapshot. The gate uses official scores and the flow exit reason.](assets/img/architecture.svg)](assets/img/architecture.svg)

## What the agent sees

**EvoKernel schedules work outside the coding agent's own harness.** A fresh
Claude Code, Codex or Antigravity (`agy`) session has no built-in knowledge of
round deadlines, what survives a handoff or which GPU results count toward
acceptance. We designed the built-in [`hiker-framework` skill](skills/hiker-framework/SKILL.md)
to explain these rules to the agent inside the sandbox.

For example, an agent with five minutes left can save its findings in `state/` for
the next round.

| What the agent needs | Where it learns it |
|---|---|
| How rounds, handoffs, GPU access and submissions work | Built-in `hiker-framework` skill |
| Task interface, local hardware, metric and quota | Generated `task/SPEC.md` |
| Role, deadline and any required implementation language | This round's prompt |
| Exact arguments for each command | `hiker <command> --help` |

EvoKernel mounts the skill for all three CLIs and points to it in the task brief.
Whether the agent reads it depends on the session. Extra optimization and
profiling skills are [optional](docs/running.md#skills).

## Shared memory

By default, each Claude Code task keeps its own auto-memory. A flow can still
pass notes between rounds of the same task through `state/`.

To reuse lessons across tasks and runs, set `memory_sharing: on` at the top level
of `run.yaml`. All Claude Code sessions in runs that opt in share the same writable
`shared-memory/` directory in this checkout. Populate it before starting the run.
For independent comparisons, leave sharing off. Codex and Antigravity keep their
own memory settings. See [setup and verification](docs/running.md#shared-memory).

## How a run works

```text
Host launcher reads run.yaml
  ├─ Flow per task → agent rounds in one workspace container per run
  │    ├─ hiker gpu-run / selftest → hiker-gpud → borrowed GPU
  │    └─ hiker submit → commit → snapshot pre-check → outbox → host queue → ticket
  ├─ Broker → evaluate the submitted snapshot → ledger/submissions.csv
  └─ Gate → compare official scores and check the flow's exit reason
```

**Official evaluation runs in the background.** By default, `hiker submit` returns
a ticket once the snapshot passes the pre-check and the host queues the submission.
The agent can keep optimizing the kernel while the host evaluates the submitted
snapshot, then check the result with `hiker status <ticket>`.

The workspace has no GPU or Docker socket. The host assigns GPUs. With the Docker
backend, each GPU job runs in a short-lived container. Selftests help the agent
iterate. The gate uses the host's official scores and the flow's exit reason to
decide whether the task is complete.
See [submission and GPU scheduling](docs/submit_and_gpu.md) for the two paths.

## First run

Use a Linux host with an NVIDIA GPU, Python 3.9+, Docker with Buildx and the
NVIDIA Container Toolkit. (Other accelerators — e.g. Huawei Ascend 910C — use a
vendor backend plugin instead of the NVIDIA images; see
[Accelerator plugins and other hardware](#accelerator-plugins-and-other-hardware).)
The commands below use Git and
[`uv`](https://docs.astral.sh/uv/getting-started/installation/). You also need an
API key for your model provider. Allow about 40 GB for images plus space for datasets
and run artifacts. The [setup guide](docs/running.md) covers pip installation,
mirrors, shared machines and troubleshooting.

### Installation

```bash
git clone --recurse-submodules https://github.com/infinigence/EvoInf-EvoKernel.git
cd EvoInf-EvoKernel
uv sync --no-dev
source .venv/bin/activate
uv pip install datasets huggingface-hub
(cd bench_repo && bash scripts/download_data.sh)
ls bench_repo/data/benchmark bench_repo/data/flashinfer-trace
bash infra/build.sh
```

Check that the download populated both directories. If the build reports tags
different from the defaults, [select the images](docs/images.md#select-the-images)
before starting either process.

Start the GPU daemon in this terminal. The example uses GPU 0 for both agent
requests and host evaluations. Configure the two GPU lists independently with
`--gpus` here and `gpu.gpus` in `run.yaml`. The daemon writes its log next to
the socket, by default at `/tmp/hiker-gpu/daemon.log`.

```bash
mkdir -p runs
hiker-gpud --allow "$PWD/runs" --gpus 0
```

### Configure one task

In a second terminal in the repository root, activate the same environment and
apply the same image overrides, if any. Create a single-agent run.

```bash
source .venv/bin/activate
hiker new ralph_loop_variants/basic
```

`hiker new` prints the path to the new run directory. In `runs/<run-id>` below,
replace `<run-id>` with the directory name. Set
`DEEPSEEK_API_KEY` in its `secrets.env` and replace the generated `run.yaml`
with this example. It runs DeepSeek Flash through Claude Code.

```yaml
select:
  categories: {L1: {limit: 1}}
  budget: 2h
flow:
  name: ralph_loop_variants/basic
  agents:
    - name: writer
      driver: claude
      model: deepseek-flash
      api_key_env: DEEPSEEK_API_KEY
      base_url: https://api.deepseek.com/anthropic
gpu: {gpus: [0]}
submit: {max_submissions: 12, min_interval_seconds: 180}
eval: {abab: true}
memory_sharing: off
```

[Run configuration](docs/run_config.md) has Codex and Antigravity examples, the
defaults used when fields are omitted, and a two-agent setup.

### Run and inspect the result

```bash
RUN="runs/<run-id>"
hiker run "$RUN"
hiker report "$RUN"
cat "$RUN/summary.tsv"
```

The scorecard lists the verdict, best score and commit for each task. The submission
count includes the seed, which consumes no quota. Once the gate has selected a scored
commit, list the files in it with `git -C "$RUN"/tasks/*/submit ls-tree --name-only best`.
This command assumes a single task.
See [monitoring and recovery](docs/running.md#monitor-a-run) before restarting a
run, since a retry can overwrite round logs.

## Flows

| Flow or family | How it works |
|---|---|
| `ralph_loop_variants` | One agent refines its own kernel over successive rounds |
| `ralph_loop_variants/lower*` | An agent lowers a DSL kernel to CUDA C++ and then PTX through rewrites or compiler-generated code |
| `flame_chase_variants` | Any number of agents take turns in the same workspace |
| `live_weave` | Multiple agents edit concurrently in one workspace. A single agent runs serially |
| `fix_across_workloads` | One agent plans and tunes across workloads, the other integrates and submits |
| `predict_then_calibrate` | An advisor intervenes when the writer stalls |
| `plan_bestof_merge` | Agents try alternatives in parallel worktrees before a merge |

The template starts with one agent. Configure the roster explicitly for multi-agent
flows. See [all 18 flows and their parameters](docs/run_config.md#choose-a-flow)
or [write a flow](docs/flow_abstraction.md).

## Visualize runs

### Track a flow's progress

Use [`step_curve`](.claude/skills/step_curve/SKILL.md) to see which agent set each
new best score. The chart tracks elapsed wall time, cumulative output tokens and
estimated API cost at each improvement. In this three-agent Flame Chase run, the
SOL score rose from 0.5214 to 0.9181 at an estimated cost of $37.98.
[Open the full chart (PDF)](assets/img/step_curve.pdf).

![Flame Chase score improvements by agent, elapsed time, output tokens and estimated cost](assets/img/step_curve.png)

### Monitor a shared GPU queue

When tasks share GPUs, use [`gpu_queue`](.claude/skills/gpu_queue/SKILL.md) to
track wait times and GPU occupancy. Pass the daemon log and one `--run` per run
directory to include seed and official evaluations. Rerun the
[plotting command](docs/running.md#monitor-gpu-requests) to refresh the chart.

In this example, concurrent runs shared eight GPUs. At the peak, `hiker-gpud` had
26 requests waiting or running. [Open all six panels (PDF)](assets/img/gpu_queue.pdf).

![Peak requests in flight and 90th-percentile GPU wait times in 15-minute intervals](assets/img/gpu_queue.png)

## Scoring and evaluation

For [SOL-ExecBench](https://github.com/NVIDIA/SOL-ExecBench) tasks, EvoKernel uses the
benchmark's recorded baseline and speed-of-light estimate for each workload.

```text
sol_score = (baseline - sol) / ((latency - sol) + (baseline - sol))
```

A score of 0.5 ties the baseline, 1.0 reaches SOL, and a failed workload scores
zero. The task score is the mean over all workloads. The reference implementation
supplies the starting kernel. Hardware, clocks and contention affect local timings.
Read the [scoring notes](docs/running.md#interpret-scores) before comparing runs.

## Benchmark results

We report [42 runs on one L2 operator](docs/benchmarks.md) across 18 flows and three
models with an eight-hour budget per run. Both Flame Chase variants used the
same three-model relay. For each of the two lowering variants below, we show the
highest score among DeepSeek, Kimi and GLM.

| Flow | Model ID or lineup | Seed → best | Estimated cost |
|---|---|---:|---:|
| `predict_then_calibrate` | `deepseek-v4.1-flash-1017` (writer)<br>`kimi-k3.1-pro` (advisor) | 0.5212 → 0.9316 | $5.60 |
| `live_weave` | `deepseek-v4.1-flash-1017` + `kimi-k3.1-pro` | 0.5209 → 0.9002 | $62.98 |
| `fix_across_workloads` | `kimi-k3.1-pro` + `deepseek-v4.1-flash-1017` | 0.5212 → 0.8572 | $48.89 |
| `plan_bestof_merge` | `kimi-k3.1-pro` + `glm-5.4` + `deepseek-v4.1-flash-1017` | 0.5214 → 0.8165 | $33.77 |
| `flame_chase_variants/basic` | `deepseek-v4.1-flash-1017` → `kimi-k3.1-pro` → `glm-5.4` | 0.5214 → 0.9181 | $37.98 |
| `flame_chase_variants/critic` | `deepseek-v4.1-flash-1017` → `kimi-k3.1-pro` → `glm-5.4` | 0.5217 → 0.7698 | $35.43 |
| `rewrite-prompt` | `glm-5.4` | 0.5213 → 0.8228 | $48.84 |
| `compiler-script` | `glm-5.4` | 0.5212 → 0.7816 | $29.70 |

In `rewrite-prompt`, the agent rewrites Triton into CUDA C++ and then PTX,
choosing when to switch stages. In `compiler-script`, the scheduler controls
the transitions from TileLang to CUDA C++ to PTX, and the agent starts each
new stage from compiler output. See the [full flow names](flows/ralph_loop_variants/README.md)
for use in `run.yaml`.

Each row represents a single run. We estimate costs using published API prices.
The [full table](docs/benchmarks.md) includes driver details, failed runs and the
cost calculation. Since each configuration ran only once, these results cannot
establish a model ranking or isolate the effect of a flow.

## Custom operators

Start with a reference implementation, a definition and a workload list.
[Custom operators](docs/custom_ops.md) covers optional baselines, speedup scoring
and custom evaluators. See [RMSNorm](ops/Examples/rmsnorm) for a worked example.

```bash
hiker op init ~/my_op --name my_op
hiker op check ~/my_op
hiker op add ~/my_op
```

Select the installed operator with `select: {operators: [Custom/my_op]}`.

## Accelerator plugins and other hardware

EvoKernel talks to hardware through an `AccelBackend` contract
(`src/hiker/gpu_runner/accel/`). Adding a vendor does **not** require editing the
core framework: fill in the JSON template, generate an external plugin `.py`, and
drop it into a plugin directory.

```bash
cp src/hiker/gpu_runner/accel/backends/_template.json ~/mycard.json
# fill name / vendor / cli / images / profilers / query / docker_device_args / ...
hiker accel check ~/mycard.json
hiker accel gen   ~/mycard.json -o ~/.config/hiker/accel.d/mycard.py
export HIKER_ACCEL=mycard            # or let auto-detection find its CLI
export HIKER_ACCEL_PLUGIN_DIR=~/.config/hiker/accel.d   # optional: any plugin dir
```

Plugin directories (`/etc/hiker/accel.d/`, `~/.config/hiker/accel.d/`,
`HIKER_ACCEL_PLUGIN_DIR`) are scanned at startup; classes defined in them are
auto-registered into `accel.BACKENDS` / `accel.BACKEND_CLASSES`, mounted read-only
into the agent and exec containers, and exposed through `HIKER_ACCEL_PLUGIN_DIR`.

**Container images** are not stored in the repository. The framework only knows
their tags, which point at images in the host's Docker daemon:

- `agent_image` — agent workspace container and `hiker gpu-run` dev containers
  (Ascend example: `solx-agent-ascend:cann921-claude2.1.326`)
- `eval_image` — seed / selftest / submit / official evaluation (Ascend example:
  `solx-eval-ascend:vllm034-cann930`)

They are configured, in order of precedence, by the backend plugin fields
`agent_image` / `eval_image` (in JSON or the backend class), runtime env vars
`HIKER_AGENT_IMAGE` / `HIKER_EVAL_IMAGE`, or the built-in backend defaults
(`accel/backends/nvidia.py`, `accel/backends/ascend.py`). The framework never
builds or pulls images; `docker images` must already show them. NVIDIA's are
built by `infra/build.sh`; other vendors supply and tag their own. Both images
must `exec "$@"` from their entrypoint (the agent workspace runs `sleep infinity`,
dev containers run `bash -c <wrapper> ...`, and eval containers run
`python3 <problem>/eval.py ...`).

The Huawei Ascend 910C backend is a worked example: a fill-in JSON at
`src/hiker/gpu_runner/accel/backends/_example_ascend.json` can be checked and
generated into a plugin with `hiker accel check` / `hiker accel gen`. A task
packaged in the standard custom-op format is selected with
`select: {operators: [<Category>/<name>]}` and runs on the stock provider and
evaluator; no vendor- or task-specific code is added to `src/`.

Three documents cover this area — read the first two when adding a hardware
vendor, the third when you also need to package or run a task:

| Document | What it contains | When to read it |
|---|---|---|
| [Hardware backends](docs/hardware_backends.md) | The `AccelBackend` interface (fields and methods), built-in backends, detection order, and the registration checklist | You are implementing a vendor backend (the contract) |
| [Hardware plugin guide](docs/hardware_plugin.md) | External plugin directories and startup loading, the JSON template → `hiker accel check` / `hiker accel gen` workflow, `skill_sources`, and real-hardware verification steps | You want to install a vendor plugin without editing the repository |
| [Adaptation guide](docs/adaptation_guide.md) | End-to-end usage guide: (1) hardware layer, (2) agent and judger containers plus container-image configuration, (3) task standard — custom-op five files, `traces.jsonl` contract, metric, quick/full subsets, snapshots, custom-op mapping | You are porting hardware or packaging/running a task |

The Huawei Ascend 910C setup is a worked example of all three layers: the vendor
JSON at `src/hiker/gpu_runner/accel/backends/_example_ascend.json` -> generated
plugin in a plugin directory, and tasks packaged in the standard custom-op format
under `ops/<Category>/<name>/`.

## Documentation

| Goal | Guide |
|---|---|
| Set up a machine, run, resume or inspect logs | [Running EvoKernel](docs/running.md) · [Images](docs/images.md) |
| Select a flow, driver or budget | [Run configuration](docs/run_config.md) |
| Debug a run | [Exit codes](docs/return_code.md) · [Pitfalls](docs/pitfalls.md) |
| Understand host scheduling | [Design](DESIGN.md) · [Queues and GPUs](docs/submit_and_gpu.md) |
| Explore hardware support | [Hardware backends](docs/hardware_backends.md) · [Plugin guide](docs/hardware_plugin.md) |
| Port to another vendor / package a task | [Adaptation guide](docs/adaptation_guide.md) |
| Compare runs | [Experiment data](docs/benchmarks.md) · [Plotting tools](docs/running.md#tooling) |

## Contributing

> [!NOTE]
> Codex and recent versions of Claude Code can read [AGENTS.md](AGENTS.md) directly.
> See [coding agent setup](CONTRIBUTING.md#coding-agents) for version requirements.
> For kernel tasks in the sandbox, see [What the agent sees](#what-the-agent-sees).

See [CONTRIBUTING.md](CONTRIBUTING.md) for development setup, tests, flow review
and the pull request checklist.

## License

[Apache License 2.0](LICENSE)

## Acknowledgements

- Thanks to [NVIDIA SOL-ExecBench](https://github.com/NVIDIA/SOL-ExecBench) for the
  benchmark, evaluator and recorded baselines.
- Thanks to [humanize](https://github.com/humanfia/humanize) by humanfia for insights
  that informed EvoKernel's flow design.
