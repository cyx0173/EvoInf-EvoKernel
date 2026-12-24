# Working on EvoKernel

These instructions cover the EvoKernel repository and its `hiker` CLI. If a flow
launched you to optimize a kernel under `runs/`, follow the round prompt, the task's
`task/SPEC.md` and the [hiker-framework skill](skills/hiker-framework/SKILL.md).
EvoKernel supplies those instructions inside the sandbox separately from this guide.

## Where to start

EvoKernel runs coding agents on GPU kernel tasks. The host launcher reads `run.yaml`,
materializes each task and starts one workspace container per run. A flow schedules
rounds for each task. The host broker evaluates submitted commits, and the gate
decides whether a task is complete.

| Work | Read first | Implementation |
|---|---|---|
| Architecture or invariants | [Design](DESIGN.md) | `src/hiker/orchestrator/` |
| Run setup, configuration and results | [Running](docs/running.md), [configuration](docs/run_config.md) | `orchestrator/plan.py`, `cli/main.py` |
| Flow, prompt or driver | [Flow SDK](docs/flow_abstraction.md) | `flows/<name>/`, `src/hiker/flow/` |
| Sandbox instructions | [Framework skill](skills/hiker-framework/SKILL.md) | `bench/adapters/sol_execbench/provider.py`, `infra/container.py` |
| Submission, GPU leases or execution | [Queues and GPUs](docs/submit_and_gpu.md) | `submit/`, `gpu_runner/` |
| Scoring and custom operators | [Custom ops](docs/custom_ops.md) | `bench/adapters/sol_execbench/`, `cli/op.py` |
| Accelerator support | [Hardware backends](docs/hardware_backends.md) | `gpu_runner/accel/` |
| Debugging | [Exit codes](docs/return_code.md), [pitfalls](docs/pitfalls.md) | `flow/budget.py`, `flow/drivers/` |

Package paths above are relative to `src/hiker/`. The separate top-level `infra/`
contains the Dockerfile, build script, container wrapper and Claude settings.

## Preserve these boundaries

- **Scoring and acceptance.** The broker evaluates a `git archive` snapshot of the
  submitted commit. The gate uses official scores and the flow's exit reason.
  Flows can read scores for scheduling. Keep selftests out of the gate and use
  workspace fingerprints only to track activity. Never infer verdicts from logs.
- **Submission.** Keep the synchronous snapshot pre-check before enqueueing.
  Official evaluation happens asynchronously. The broker rechecks quota and
  interval on the host. Pending and running tickets count against quota. The seed
  is exempt. Keep ledgers, queues, task statements and run state read-only to agents.
  Route submission requests and selftest records through the outbox. Agents can
  edit code in `submit/` and write handoff notes in `state/` directly.
- **Baselines.** Use the pinned workload table for SOL-ExecBench. Live reference
  timings diagnose jitter. For custom ops, freeze measured baselines before agents
  start and keep `baseline.py` out of the agent's workspace. Check the metric before
  comparing scores across tasks.
- **Isolation.** Keep the workspace free of GPU devices and the Docker socket.
  The host controls images, mounts, privileges and GPU selection. Keep exec
  containers scoped to one task and the read-only benchmark. Preserve the masks
  for other runs, custom op sources and disabled shared memory.
- **Lifecycle.** Preserve cleanup on normal exit, exceptions, SIGINT and SIGTERM.
  Test changes against `tests/test_launcher_signal.py`. A round ends when the
  matching in-container sentinel arrives or the driver times out.
- **Configuration.** Put model settings under `flow` and keys in the run's
  `secrets.env` or the host environment. Never put keys in `run.yaml`. Keep host
  CLI homes out of containers and provider overrides out of `infra/claude-settings.json`.

## Changing flows and running experiments

- Never edit shared prompts during a live experiment. Templates are read every
  round. Copy the entire flow into the run directory and set `flow.dir: flow`
  for run-specific changes. Keep frozen variants reproducible.
- Define one `Flow` subclass per `flow.py`. Use the SDK for driver calls, timeout
  handling, backoff, effort, logging and accounting. Compute the round limit once
  with `self.round_timeout(task)` and show the effective limit in the prompt.
  Half the budget is the default cap per round. Early exits allow more rounds.
- Check the roles and stop conditions against the selected flow. The generated
  `hiker new` template has one agent and overrides several code defaults.
  Inspect `flow.log` and `flow_result.json` to verify what actually ran.
- Review flow and prompt changes with the [flow-critic checklist](.claude/agents/flow-critic.md).
  Check `tests/test_flow_prompts.py` and the flow count in `tests/test_flow_base.py`.
- Set the daemon's `--gpus` for agent requests and `gpu.gpus` for seed and official
  evaluations. Keep benchmark paths and lease directories consistent. Restart
  `hiker-gpud` after changing GPU runner code or image settings once requests drain.
- Never rename a live run. Rerunning a directory skips terminal tasks and restarts
  unfinished tasks with a fresh budget. Preserve round logs first if needed.
  See the [run directory layout](docs/running.md#run-directory-layout) for the files to inspect.

## Before submitting a change

Follow [CONTRIBUTING.md](CONTRIBUTING.md). Run these checks before and after edits.

```bash
ruff check .
python -m pytest --cov=hiker --cov-report=term-missing
```

- Keep Python 3.9 compatibility. Use Ruff for lint only. Explain rule changes and
  coverage exclusions in `pyproject.toml`, which defines the coverage threshold.
- Keep tests hermetic with temporary directories, monkeypatching and local git.
  Keep Docker, GPUs, sockets, network access and model CLIs out of unit tests.
  `tools/smoke_flow.py` exercises scheduling without a GPU.
- Update the relevant user documentation when behavior changes. Keep repository
  instructions here and sandbox guidance in `skills/hiker-framework/SKILL.md`.
  Record design changes in `DESIGN.md` first and new pitfalls in `docs/pitfalls.md`.
