# ralph_loop_variants -- the single-agent serial-round family

`basic` is the reference implementation of the shape: one agent, serial rounds, convergence on
idle rounds (`name = "ralph_loop"`). `critic` is the same scheduling shape with the convergence
exit removed and a relaxed infrastructure circuit breaker, plus a prompt carrying the hard
technical constraints (`name = "ralph_loop_critic"`); it is the flow formerly called
`ralph_loop_plus`.

The nine remaining directories are **prompt variants of `basic`** for the DSL x multi-level
lowering comparison. The first six (three single-language + three `-prompt`) started out as the
run-specific flows of the first comparison batch; since then they have had two changes (see below).
The three `-script` groups were added later as a control.

| Directory | Route | Who decides the stage switch | `msg` prefix in `submissions.csv` |
|---|---|---|---|
| `basic` | free choice (the agent picks the language) | -- | -- |
| `critic` | CuTe DSL required by the prompt | -- | -- |
| `cute-only` | CuTe DSL all the way | -- | `[stage=1-cute]` |
| `triton-only` | Triton only | -- | `[stage=1-triton]` |
| `tilelang-only` | TileLang only | -- | `[stage=1-tilelang]` |
| `lower-compiler-tilelang-cuda-ptx-prompt` | TileLang -> CUDA C++ -> PTX, each level's starting point lowered by the compiler | agent (per the prompt) | `[stage=1-tilelang]` / `2-cuda` / `3-ptx`; the `lowered as-is` rows measure what the lowering itself gains or loses |
| `lower-rewrite-triton-cuda-ptx-prompt` | Triton -> CUDA C++ -> PTX, each level's starting point rewritten by hand by the agent | agent (per the prompt) | `[stage=1-triton]` / `2-cuda` / `3-ptx`; the `rewrite as-is` rows measure what the rewrite itself gains or loses |
| `lower-rewrite-cute-cuda-ptx-prompt` | CuTe DSL -> CUDA C++ -> PTX, same as above | agent (per the prompt) | `[stage=1-cute]` / `2-cuda` / `3-ptx`, same as above |
| `lower-compiler-tilelang-cuda-ptx-script` | same as `-prompt` | **the flow script** | same as `-prompt` |
| `lower-rewrite-triton-cuda-ptx-script` | same as `-prompt` | **the flow script** | same as `-prompt` |
| `lower-rewrite-cute-cuda-ptx-script` | same as `-prompt` | **the flow script** | same as `-prompt` |

**Two stage-switching mechanisms for multi-level lowering** -- both use **the same stage-switching rules**; they
differ only in who decides and who enforces:

- (a) this stage already has an official submission beating "this stage's entry score" (the run-wide BEST when
  the stage was entered; for stage 1 = seed) by >= 0.02, and the last two submissions in this stage did not
  improve further -> the switch may happen early;
- (b) time gates: once the task's remaining time drops to **2/3** of the total budget, stage 2 must already be
  entered; at **1/3**, stage 3 (a 12h budget = 4h / 4h / 4h).

**`-prompt`**: both rules are written in the prompt; every round the agent converts them to absolute times with
`date -u` and decides for itself. flow.py is just `ralph_loop` and knows nothing about stages. In practice some
tasks overran the gates, which is exactly why the `-script` control group was added.

**`-script`**: flow.py (`class RalphLoopStaged`, `name = "ralph_loop_staged"`) decides and enforces between rounds:

- **(b)**: the stage table is computed proportionally at start (run.yaml can override it with
  `flow.stage_gates: [g2, g3]`; the fractions in the prompt are rendered via `{{GATES_HUMAN}}` and follow it).
  Per-round cap = min(`round_timeout`, time to this stage's deadline): **a round never crosses a gate**; it is
  force-killed at the deadline, and the next round's prompt states the new stage, entry score, deadline and stage
  table directly in the "Current stage (set by the scheduler)" section. If less than `min_round_secs` of the
  current stage is left, the next stage starts early. The TIMEOUT from a gate kill does not count toward the
  infrastructure circuit breaker.
- **(a)**: checked from the ledger after every round (only rows with this stage's prefix and `eval_status=ok`
  count; threshold `flow.plateau_eps`, default 0.02).
- **Idle-based convergence is exactly as in `ralph_loop`** (`max_idle` consecutive zero-change rounds in any stage
  -> converged), and the prompt does not mention it either -- so the agent cannot "play dead" to get pushed into
  the next stage.
- **Reconciliation**: every round, `[stage=...]` is checked against the stage at **submission time** (a ticket
  submitted at the end of one stage that lands in the next is not flagged); for the new stage's as-is
  (`lowered as-is` / `rewrite as-is`, without FAILED), queued tickets are considered too, and
  `[stage=<stage>] as-is FAILED` written in JOURNAL counts as accounted for; otherwise a reminder is issued, at
  most `flow.as_is_reminders` times per stage (default 2). The first round of a new stage is told the previous
  stage's best commit directly (after the kill it is a brand-new process, so this saves digging through
  STATE.md). **Reminders only, nothing is blocked** -- the deliverable's language and the faithfulness of the
  as-is version are still up to the agent; when reviewing, look at the ledger prefixes and at the
  "Stage reconciliation mismatch" / "round N dispatch ..." lines in flow.log.
- Stage history goes to `logs/stages.json` and into the `stages` field of `flow_result.json`; when the launcher
  restarts (budget recomputed), the run resumes from the highest stage prefix seen in the ledger, so the agent
  never moves back.
- The prompt differs from the `-prompt` version in exactly three places: the "When to switch" block, the last
  line of the STATE observation section ("Stage-switch decision" -> "Stage reconciliation"), and the added
  "Current stage (set by the scheduler)" section -- `tests/test_staged_lowering_flows.py` pins everything else
  as byte-identical.
- **Known, deliberately accepted difference**: in `-prompt` a single round can span stages (without
  `max_round_secs`, a round can last up to 6h, and the context survives the switch); `-script` kills at every
  gate, so the context is reset at each switch. To make the round structure of the two groups similar, give both
  `max_round_secs ≈ budget / 3`. Production runs should always set `max_infra_streak: 30`.

**Prompt configuration**

- The `-prompt` variants switch stages when the remaining budget reaches two thirds and one third
  of the total, or earlier if progress plateaus.
- All nine prompts use the "Local GPU" line in `SPEC.md` for architecture-specific guidance.
  For instructions that require an architecture-specific target, substitute the local SM number
  in `sm_XYa` (for example, `sm_100a` on SM100 GPUs). The prompts assume nvcc 13.1 and PTX 9.1.

- **The `flow.py` of the three single-language groups and the three `-prompt` groups is identical** -- it is
  `flows/ralph_loop_variants/basic/flow.py` (`class RalphLoop`); all the differences are in `prompts/round.md`. The nine prompts
  are byte-identical apart from the DSL choice, the multi-level rewrite, and the stage-switching mechanism. The
  original prompts were produced by a generator script that is not part of this repo, so what is stored here is
  the output itself.
- **flow.py is a frozen copy and does not follow `ralph_loop`.** Whatever is fixed in `flows/ralph_loop_variants/basic/flow.py`
  later (e.g. the spurious `converged` at the tail of the budget, see below) is not synced here automatically.
  The flow invariants in `tests/test_flow_prompts.py` / `tests/test_flow_base.py` still cover these nine; the
  `-prompt` / `-script` gate and scheduling contracts are pinned in `tests/test_staged_lowering_flows.py`.
- **Changing a prompt here = changing the experimental conditions**: templates are re-read every round, so a run
  that references the in-repo copy directly (option A below) sees the change immediately. For machine-specific
  edits, use option B and edit the copy in the run directory.

## Fork experiment: showing whether "lowering beats not lowering"

The `-script` flow.py has the following optional switches that, together with `tools/stage_fork.py`, run
a three-way comparison **from the same starting point, forking at the moment of a stage switch**: **A** runs all
three stages as planned; **B** forks off at the moment A switches to stage 2 and stays in stage 1, using up A's
remaining budget; **C** forks off at the moment A switches to stage 3 and stays in stage 2, using up the remaining
budget. Each task gets three results, sharing the history before the fork.

| Switch | Set on | Effect |
|---|---|---|
| `checkpoint_on_advance: true` | A | On every stage switch (between rounds, before the next round starts), copy the task directory into `logs/checkpoints/NN-<old stage>-to-<new stage>/` (`task/` + `meta.json`, written as `.tmp` then renamed). `logs/` `queue/` `outbox/`, profiling artifacts, lock files and single files > 64MB are not copied; the ledger is copied under file_lock |
| `lock_stage: <stage>` | B / C | Stay in this stage throughout; neither switching rule applies; the stage block says "no more stage switches", and rule (b)'s gates are rendered as "not applicable to this run". When the locked stage is > 1, as-is is judged from this stage's ledger rows from before the fork, and there is no "first round of a new stage" note |
| `round_offset: N` | B / C | Prompt round numbers start at N+1, continuing A's JOURNAL numbering |
| `budget_total_secs` | B / C (and a resumed A) | The prompt's "total budget" shows A's total (the fork run's own budget is A's remainder). When the stage is not locked and this exceeds the run's budget (A resumed midway), the stage table is laid out on it and shifted by the part already used, so the gates line up with the original plan to the second |
| `idle_advances: true` | A / B / C | When not in the last stage and not locked, `max_idle` consecutive zero-change rounds -> switch to the next stage (writing a checkpoint) instead of ending the whole task as converged; every stage switch resets the idle count. Locked runs still converge as usual |

`fork_of` only records provenance; it is written, together with the items above, to `logs/stages.json` and to
`stages` in `flow_result.json`.

`tools/stage_fork.py`:
- `watch <A run> ...`: scans A's checkpoints every 30s; for each new one it forks and starts `hiker run` in the
  background, recording it in `--state` (a restart does not fork twice); once all of A's launchers have exited it
  does one last pass and exits.
- `fork <A run> <checkpoint>`: fork one by hand.
- A fork run = A's run.yaml verbatim, changing only `select.budget` (= A's remaining budget at the checkpoint, in
  seconds) plus the fork settings above + `fork_of`; A's flow directory copy and secrets.env are copied verbatim;
  task directory = the checkpoint's `task/`, and every absolute path of A's run directory in text files is
  replaced with the fork run's (the fork run's container cannot see A's directory; `.git/` internals and binaries
  are left alone). When the launcher sees that the ledger already has rows, it skips the seed evaluation and
  reuses the existing submit repo. Slug: the first `-A-` in A's slug becomes `-B-` / `-C-`.
- The fork run and A's next round start from a **byte-identical** workspace (the checkpoint is written
  synchronously in the flow process, not by external polling); the only difference is the "Current stage" section
  of the prompt. Give all three the same `max_round_secs` (e.g. budget / 3) so that B / C round boundaries line
  up with A's gates.
- When comparing scores, B / C's "shared history before the fork" is the rows of A's ledger whose `ts_submit` is
  earlier than the fork time (tickets still being evaluated at the fork and landing in A's ledger later count too).
- **Spurious convergence at a stage's tail can void a whole task**: with `ralph_loop`'s old settings
  `min_round_secs: 120` / `max_idle: 5`, only a few minutes are left per round right before a stage deadline; the
  agent only updates notes, a round takes tens of seconds and is judged IDLE, and 5 in a row mean `converged`:
  **a whole 12h task ended in stage 1**, and no checkpoint was ever written. Fork experiments should always use
  `min_round_secs: 1800` (with less than 30 minutes left, switch stages / finish instead of starting an empty
  round), `max_idle: 8`, and `idle_advances: true`.
- **[Fixed] A run forked from the CUDA / PTX stage was reset to the seed on startup.** The launcher's
  `prepare_task` used to treat a missing `submit/kernel.py` as a fresh directory, writing a reference-derived
  `kernel.py` and overwriting `solution.json` back to `pytorch`; in the CUDA stage A often deletes `kernel.py`
  (the deliverable is just `kernel.cu`), so a fork started with its workspace already reverted to the seed (HEAD
  unchanged; `git status` showed ` M solution.json` + `?? kernel.py`). Now the starting point is written only when
  **both** `kernel.py` and `solution.json` are missing (`provider.materialize`, invariant in
  `tests/test_provider.py`). To check a fork: `git -C <fork>/tasks/*/submit status` should show no changes other
  than the text files whose paths were rewritten.

## Using it in run.yaml

**A. Reference the in-repo copy directly**: write the path relative to `flows/` as the flow name.

```yaml
flow:
  name: ralph_loop_variants/cute-only
```

`hiker new ralph_loop_variants/cute-only --slug deepseek-l1x4` creates
`runs/<yymmdd-hhmmss>-ralph_loop_variants-cute-only-deepseek-l1x4/` (the `/` becomes `-` in the directory name).

**B. Copy it into the run directory (recommended)**:

```bash
hiker new ralph_loop_variants/cute-only --slug deepseek-l1x4        # prints runs/<id>
cp -r flows/ralph_loop_variants/cute-only runs/<id>/flow
```

```yaml
flow:
  name: ralph_loop_variants/cute-only
  dir: flow                      # relative paths are anchored to the run directory
```

The run directory is then self-contained; later changes to the in-repo copy do not affect it, and
machine-specific prompt edits touch only this copy. Keep the selected variant name for attribution. When `dir`
is set, `name` is not used to find the flow; it only goes into logs, `meta.json` / `flow_result.json`, and the
directory-name check.

## What to change on another machine

`provider.detect_gpu()` fills in the local architecture during task preparation. Check whether
agents share GPUs and whether Nsight Compute can collect counters with the host driver and
`gpu-run` permissions. Update the corresponding guidance in the run-specific prompt if needed.

## The rest of run.yaml

This example runs DeepSeek Flash on four tasks. Adjust the GPU list and lease
directory for your host.

```yaml
select:
  operators:
    - L1/020_vision_patch_merger_spatial_shuffle_mlp                 # compute-bound
    - L1/030_attention_output_projection_with_residual               # compute-bound
    - L1/080_adaptive_layernorm_continuous_with_modulation           # memory-bound
    - L1/060_fused_attention_qk_matmul_scale_mask_softmax_backward   # memory-bound
  budget: 12h

memory_sharing: off

flow:
  name: ralph_loop_variants/cute-only
  dir: flow
  min_round_secs: 120
  max_idle: 5
  max_infra_streak: 30            # default 5; during gateway outages 5 consecutive failures end the task as infra_failure
  agent_defaults:
    driver: claude
    base_url: https://api.deepseek.com/anthropic
    api_key_env: DEEPSEEK_API_KEY        # real value goes in secrets.env (0600) next to run.yaml, never in run.yaml
    effort: max
  agents:
    - {name: deepseek, model: deepseek-flash}

parallel: {tasks: 4, evals: 2}
gate:     {eps: 0.005, max_dead_ops: 3}
gpu:      {policy: LEAST_OCCUPIED}      # add gpus: [...] per machine; omitted = all GPUs
submit:   {max_submissions: 100000, min_interval_seconds: 120}
eval:     {abab: true, jitter_tol: 0.15, max_retest: 2}
seed_eval: true
eval_timeout: 2400
drain_timeout: 1800
```

- The four tasks are one good / one poor (by prior results) compute-bound task and one good / one poor
  memory-bound task.
- No `max_round_secs`, so the per-round cap is the default of half the budget, i.e. 6h.
- The three `-script` groups can use the same run.yaml (change `flow.name` to `ralph_loop_variants/<group>-script`).
  The per-round cap is still half the budget, but it is additionally clamped by the current stage's deadline: with a
  12h budget a round lasts at most 4h and never crosses a stage. Optionally set `flow.stage_gates: [g2, g3]` to change
  the stage fractions (default `[2/3, 1/3]`, requires 1 > g2 > g3 > 0); the fractions of the three `-prompt` groups
  are hard-coded in the prompt and are not affected by `stage_gates` -- so leave it alone for a `-prompt` vs
  `-script` comparison. There are also `flow.plateau_eps` (default 0.02) and `flow.as_is_reminders` (default 2).
- EvoKernel leaves GPU clock settings to the host administrator. For comparisons with the
  benchmark baseline, see [clock locking](../../docs/running.md#optional-host-setup).
