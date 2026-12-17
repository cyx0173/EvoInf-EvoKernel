# Run configuration

Create a run with `hiker new <flow>`. Edit the generated `run.yaml` and put
provider keys in `secrets.env` beside it. [Running EvoKernel](running.md) covers
the host prerequisites and how to start or resume a run.

## Two-agent example

`hiker new flame_chase_variants/basic --slug relay` creates a directory with
a **single** agent in its template. Replace `run.yaml` with the following example
to alternate DeepSeek Flash in Claude Code and DeepSeek V4 Pro in Codex.
Set `DEEPSEEK_API_KEY` in `secrets.env` and adjust the GPU list.

```yaml
select:
  categories: {L1: {limit: 1}}
  budget: 2h
flow:
  name: flame_chase_variants/basic
  max_round_secs: 1200
  min_round_secs: 120
  max_idle: 3
  agent_defaults:
    driver: claude
    base_url: https://api.deepseek.com/anthropic
    api_key_env: DEEPSEEK_API_KEY
  agents:
    - name: first
      model: deepseek-flash
    - name: second
      model: deepseek-v4-pro
      driver: codex
      base_url: https://api.deepseek.com
      api_key_env: DEEPSEEK_API_KEY
parallel: {tasks: 1, evals: 1}
gate: {eps: 0.005, max_dead_ops: 3}
submit: {max_submissions: 12, min_interval_seconds: 180}
eval: {abab: true, jitter_tol: 0.15, max_retest: 2}
gpu: {policy: LEAST_OCCUPIED, gpus: [0]}
memory_sharing: off
seed_eval: true
eval_timeout: 2400
drain_timeout: 1800
```

Each turn can run for 20 minutes. Both agents share the two-hour task budget,
workspace and submission quota. Early exits can leave time for additional turns.

## Defaults and generated values

The **omitted** column applies to handwritten configurations. The **template**
column gives the effective settings of [`hiker new`](../src/hiker/cli/main.py).
Check the generated file before launching, especially on a shared machine.
Time fields use seconds unless otherwise indicated.

| Field | Omitted | Template | Effect |
|---|---|---|---|
| `select.categories` | None | L1, limit 5 | Choose tasks by category |
| `select.operators` | None | None | Explicit task IDs, optionally with budgets |
| `select.budget` | 7200 | 2h | Wall time per task, accepts seconds or `s`, `m`, `h`, `d` |
| `flow.name` | Required | CLI argument | Directory under `flows/` with a `flow.py` |
| `flow.dir` | Use named flow | Same | Override the source of code and prompts, relative to the run directory |
| `flow.agents` | Required | One `deepseek-flash` agent | Ordered list, see [drivers](#drivers-and-credentials) |
| `flow.agent_defaults` | Empty | Claude Code, DeepSeek endpoint and `DEEPSEEK_API_KEY` | Shallow merge into each agent |
| `flow.max_round_secs` | Half the task budget | Same | Single-round limit, also bounded by remaining time |
| `flow.min_round_secs` | 300 | 120 | Start another round only with more than this much time left |
| `flow.max_idle` | 3 | 3 | Idle threshold where used, see [flow choices](#choose-a-flow) |
| `flow.max_infra_streak` | 5 or 30 by flow | Same | Consecutive API failures and timeouts per agent |
| `parallel.tasks` | 1 | 5 | Concurrent tasks |
| `parallel.evals` | 1 | 2 | Parallel host evaluations, including seed and baseline preparation |
| `submit.max_submissions` | 50 | 12 | Per task, includes in-flight tickets and excludes the seed |
| `submit.min_interval_seconds` | 120 | 180 | Interval between submissions on a task |
| `gate.eps` | 0.005 | 0.005 | Required improvement over the previous best, strictly greater |
| `gate.max_dead_ops` | 3 | 3 | Consecutive DEAD tasks that trigger the circuit breaker |
| `eval.abab` | false | true | Enable paired timings for seed and official evaluations |
| `eval.bb` | false | false | In paired mode, time the candidate twice without the live reference |
| `eval.jitter_tol` | 0.15 | 0.15 | Relative timing spread that triggers a retest |
| `eval.max_retest` | 2 | 2 | Extra retest rounds for unstable workloads |
| `eval.per_workload_timeout` | 600 | 600 | Whole evaluator pass, including reference timing |
| `gpu.policy` | `LEAST_OCCUPIED` | Same | Or `NOT_OCCUPIED` to wait for an idle GPU |
| `gpu.gpus` | All | All | Allowed indices for host evaluations. Use a list such as `[0, 1]` |
| `memory_sharing` | off | off | Claude Code [shared auto-memory](running.md#shared-memory) |
| `seed_eval` | true | true | Measure the initial commit when the ledger is empty |
| `eval_timeout` | 2400 broker, 1800 seed and baseline | 2400 for all | GPU execution timeout for host evaluations |
| `drain_timeout` | 1800 | 1800 | Limit the wait for the broker's run-wide queues before gating a task |

Choose at least one task. A category accepts `include` and `exclude` lists of task
names, `limit` and `budget`. EvoKernel filters names before applying the limit. An
explicit operator can be a string like `L1/011_rotary_position_embedding` or
`{name: L1/011_rotary_position_embedding, budget: 45m}`. Repeating a selected
task in `operators` updates its budget without scheduling it twice.
For private tasks, see [custom operators](custom_ops.md).

For paired timing, leave room in `eval_timeout` for two passes plus overhead.
Set `hiker-gpud --gpus` separately for agent selftests, pre-checks and profiling.
See [GPU policies](submit_and_gpu.md#24-gpu-selection-policies-gpu_runnerpolicypy)
and [interpreting scores](running.md#interpret-scores).

## Drivers and credentials

Each entry in `flow.agents` overrides matching fields in `flow.agent_defaults`.
The template sets `api_key_env: DEEPSEEK_API_KEY` for both DeepSeek endpoints.
Changing only the driver keeps the inherited endpoint and key variable.
Give each agent a unique `name` for logs and attribution (default `a0`,
`a1`, …), a required `model`, and any driver-specific options.

| Driver | Example `base_url` | Key variable if unspecified after merging |
|---|---|---|
| `claude` (default) | `https://api.deepseek.com/anthropic` | `ANTHROPIC_AUTH_TOKEN` |
| `codex` | `https://api.deepseek.com` | `OPENAI_API_KEY` |
| `agy` | `https://generativelanguage.googleapis.com` | `GEMINI_API_KEY` |
| `script` | Host-side `script` command for smoke tests | None |

For Antigravity, replace the entire `flow` section of the example with this block.
The CLI appends `/v1beta` itself.

```yaml
flow:
  name: ralph_loop_variants/basic
  agents:
    - name: gemini
      driver: agy
      model: "<gemini-model-id>"
      base_url: https://generativelanguage.googleapis.com
      api_key_env: GEMINI_API_KEY
```

- `api_key_env` contains a variable name. Host environment values take precedence
  over `secrets.env`. Keep the file private and exclude it from shared run archives.
- `effort` passes through as `--effort` for Claude Code and agy, or
  `model_reasoning_effort` for Codex. `extra_args` is a list of CLI arguments.
- An API failure at a failure streak of at least two can lower effort one step
  along `max → high → medium → low`. The next OK or IDLE restores it. A timeout
  increments the streak but has no backoff or effort change of its own.
  See [round classification](return_code.md).
- Keep provider settings in the run configuration. The host's Claude home stays
  outside the container. The launcher copies `infra/claude-settings.json` into a
  private home for the run. Provider variables in that file would override the driver.

## Choose a flow

All flow-specific keys below live under `flow`. Unknown keys can be ignored silently.
Inspect the selected roles and round times in `tasks/<task>/logs/flow.log`.

| Flow | Roles and stopping behavior |
|---|---|
| `ralph_loop_variants/basic` | First agent, serial rounds, converge after `max_idle` idle rounds |
| `flame_chase_variants/basic` | Serial round-robin relay, idle threshold is the larger of `max_idle` and roster size |
| `ralph_loop_variants/critic` and `flame_chase_variants/critic` | Same respective schedules with CuTe DSL and portability instructions for SM100 GPUs. No idle exit, failure threshold 30 |
| `live_weave` | Concurrent agents in one workspace. One configured agent yields a serial loop. Each worker stops independently, with no idle exit |
| `fix_across_workloads` | `small_model` acts as architect then tuner, `large_model` integrates and submits. Idle threshold is at least three rounds |
| `predict_then_calibrate` | `large_model` writes, `small_model` advises after stalls. Uses a stall counter in place of `max_idle` |
| `plan_bestof_merge` | Main plans and merges, others work in parallel worktrees. Main submits. A DONE marker signals convergence, repeated idle merges signal a stall |
| `goal_cuda` | First agent, Claude Code `/goal` with CUDA C++ output. No idle exit, failure threshold 30. Check [provider and prompt limits](pitfalls.md#10-claude-goal-mode) |
| Nine [language and lowering variants](../flows/ralph_loop_variants/README.md) | Three single-language flows, three prompt-directed routes and three scheduler-directed routes. Each uses the first agent |

**Role selection.** For the two large/small flows, missing names fall back to the
last and first agent respectively. For `plan_bestof_merge`, main is `large_model`
or the last agent, and all others explore candidates. A lone agent plays both roles.
The two critic prompts can also use prior briefs in `tasks/<task>/prev/`.

**Flow-specific defaults**

| Applies to | Keys and defaults | Planning advice |
|---|---|---|
| `predict_then_calibrate` | `max_turns: 48`, `max_rebases: 8`, `stall_trigger: 4` | A writer turn resets the stall count only on OK with changed code |
| `plan_bestof_merge` | `max_steps: 8`, `min_step_secs: 600`, `plan_retries: 2`, `sub_stagger_secs: 2` | Set `max_round_secs` and reserve at least two round caps plus a margin for each step. The start threshold is the larger of `min_step_secs` and twice `min_round_secs` |
| Lowering `-script` | `stage_gates` at 2/3 and 1/3 remaining, `plateau_eps: 0.02`, `as_is_reminders: 2` | Use decimal numbers for gates in YAML. A stage deadline shortens the round, and that timeout is excluded from the failure streak |
| Stage forks | `checkpoint_on_advance: false`, `idle_advances: false`, `round_offset: 0`, `checkpoint_drain_secs: 900`, `checkpoint_drain_poll: 10` | `lock_stage` is unset and `budget_total_secs` follows task budget. See the [fork procedure](../flows/ralph_loop_variants/README.md) |

For a one-off change, copy the whole flow to the run directory and set `dir: flow`
beside `flow.name`. Shared prompts are re-read each round. See the
[flow authoring guide](flow_abstraction.md#4-changing-prompts-for-a-single-experiment-flowdir)
before editing.

Source references for defaults include [plan.py](../src/hiker/orchestrator/plan.py),
[launcher.py](../src/hiker/orchestrator/launcher.py), [the SDK](../src/hiker/flow/base.py)
and the selected [flow](../flows/).
