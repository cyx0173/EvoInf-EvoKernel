# Benchmark results

This report covers **42 runs across 18 flows and three models** on one SOL-ExecBench task,
`L2/001_fused_vision_multihead_attention_with_norms_backward`. The batch started on
2026-12-13 at 13:25 UTC with up to 16 runs at once and an eight-hour budget per run.
Each configuration ran once with one seed. Models and lineups vary across runs,
so these results cannot establish a model ranking or isolate the effect of a flow.

| Group | Design | Runs | Runs with a scored submission |
|---|---|---:|---:|
| `ralph_loop_variants/*` | 11 flows × 3 individual models | 33 | 32 |
| `goal_cuda` | 3 models via Claude Code | 3 | 0 |
| Multi-agent | 6 flows, each with its own fixed lineup | 6 | 6 |

**Example.** In `predict_then_calibrate`, DeepSeek wrote the kernel with Kimi as
advisor. That run reached 0.9316 at an estimated $5.60. Among the single-agent
runs shown here, DeepSeek achieved the highest score of 0.9045 on
`ralph_loop_variants/critic` at an estimated $4.64.

## Reading the table

- **Seed** is the reference-derived starting kernel's [SOL score](../README.md#scoring-and-evaluation).
  **Final** is the last scored submission. **Best** is the highest scored submission
  by the agents. A dash means no scored submission. ⚠️ marks a best below the seed.
- **Subs** and **Best** exclude the seed here. EvoKernel's `summary.tsv` includes the
  seed in both the submission count and the best-score comparison. A task can therefore
  have a Best below its Seed in this table and a flat score at the gate.
- **Input** includes cache hits and misses, **Output** counts generated tokens.
  Token totals are in millions. Prices use the [rates recorded for this batch](#model-prices).
- For a new run, use `hiker report` for the scorecard and the [step_curve tool](running.md#tooling)
  for token and cost analysis. Keep each run's configuration, prompts, ledgers, CLI
  transcripts and image versions to audit a comparison.

## Results for 42 runs

| Flow | Model (driver) | Seed | Final | Best | Subs | Input (Mtok) | Cache hit (Mtok) | Cache miss (Mtok) | Output (Mtok) | Cost | Wall | Exit | Verdict |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| `predict_then_calibrate` | kimi-k3.1-pro (claude), deepseek-v4.1-flash-1017 (claude) | 0.5212 | 0.9316 | **0.9316** | 31 | 144.03 | 140.97 | 3.06 | 3.20 | $5.60 | 7.9h | budget_exhausted | ACCEPTED |
| `flame_chase_variants/basic` | deepseek-v4.1-flash-1017 (claude), kimi-k3.1-pro (claude), glm-5.4 (claude) | 0.5214 | 0.9181 | **0.9181** | 40 | 187.30 | 183.88 | 3.42 | 1.63 | $37.98 | 7.7h | converged | ACCEPTED |
| `ralph_loop_variants/critic` | deepseek-v4.1-flash-1017 (claude) | 0.5218 | 0.9045 | **0.9045** | 25 | 183.82 | 181.00 | 2.82 | 2.25 | $4.64 | 7.9h | budget_exhausted | ACCEPTED |
| `ralph_loop_variants/triton-only` | deepseek-v4.1-flash-1017 (claude) | 0.5216 | 0.9017 | **0.9017** | 22 | 156.65 | 153.42 | 3.22 | 2.49 | $4.87 | 7.9h | budget_exhausted | ACCEPTED |
| `live_weave` | deepseek-v4.1-flash-1017 (claude), kimi-k3.1-pro (claude) | 0.5209 | 0.8999 | **0.9002** | 40 | 398.05 | 392.59 | 5.46 | 3.06 | $62.98 | 8.0h | budget_exhausted | ACCEPTED |
| `ralph_loop_variants/basic` | deepseek-v4.1-flash-1017 (claude) | 0.5214 | 0.8930 | **0.8930** | 29 | 137.60 | 135.15 | 2.45 | 1.93 | $3.86 | 7.9h | budget_exhausted | ACCEPTED |
| `ralph_loop_variants/critic` | kimi-k3.1-pro (claude) | 0.5213 | 0.8899 | **0.8899** | 35 | 141.89 | 140.13 | 1.77 | 0.46 | $36.11 | 7.9h | budget_exhausted | ACCEPTED |
| `ralph_loop_variants/basic` | kimi-k3.1-pro (claude) | 0.5212 | 0.8887 | **0.8887** | 26 | 119.64 | 117.86 | 1.78 | 0.48 | $31.95 | 7.9h | budget_exhausted | ACCEPTED |
| `ralph_loop_variants/basic` | glm-5.4 (claude) | 0.5217 | 0.8870 | **0.8870** | 20 | 63.43 | 62.41 | 1.02 | 0.85 | $21.40 | 7.8h | budget_exhausted | ACCEPTED |
| `ralph_loop_variants/cute-only` | deepseek-v4.1-flash-1017 (claude) | 0.5215 | 0.8645 | **0.8645** | 23 | 179.43 | 176.32 | 3.11 | 2.14 | $4.55 | 7.9h | budget_exhausted | ACCEPTED |
| `ralph_loop_variants/triton-only` | kimi-k3.1-pro (claude) | 0.5216 | 0.8585 | **0.8585** | 32 | 206.75 | 204.28 | 2.47 | 0.70 | $52.76 | 7.8h | budget_exhausted | ACCEPTED |
| `fix_across_workloads` | kimi-k3.1-pro (claude), deepseek-v4.1-flash-1017 (claude) | 0.5212 | 0.8563 | **0.8572** | 18 | 194.97 | 189.73 | 5.24 | 1.01 | $48.89 | 7.8h | budget_exhausted | ACCEPTED |
| `ralph_loop_variants/critic` | glm-5.4 (claude) | 0.5216 | 0.8419 | **0.8419** | 12 | 118.57 | 117.43 | 1.13 | 0.82 | $35.71 | 7.8h | budget_exhausted | ACCEPTED |
| `ralph_loop_variants/tilelang-only` | deepseek-v4.1-flash-1017 (claude) | 0.5217 | 0.8418 | **0.8418** | 18 | 93.53 | 91.72 | 1.81 | 1.16 | $2.48 | 7.9h | budget_exhausted | ACCEPTED |
| `ralph_loop_variants/lower-rewrite-triton-cuda-ptx-script` | deepseek-v4.1-flash-1017 (claude) | 0.5217 | 0.8381 | **0.8395** | 40 | 270.88 | 267.80 | 3.09 | 2.08 | $5.03 | 7.6h | budget_exhausted | ACCEPTED |
| `ralph_loop_variants/lower-rewrite-triton-cuda-ptx-script` | kimi-k3.1-pro (claude) | 0.5217 | 0.7342 | **0.8282** | 40 | 331.30 | 329.07 | 2.23 | 0.64 | $76.71 | 7.8h | budget_exhausted | ACCEPTED |
| `ralph_loop_variants/lower-rewrite-triton-cuda-ptx-prompt` | glm-5.4 (claude) | 0.5213 | 0.8195 | **0.8228** | 21 | 168.39 | 167.27 | 1.12 | 0.86 | $48.84 | 7.6h | budget_exhausted | ACCEPTED |
| `plan_bestof_merge` | kimi-k3.1-pro (claude), glm-5.4 (claude), deepseek-v4.1-flash-1017 (claude) | 0.5214 | 0.8165 | **0.8165** | 8 | 133.84 | 131.16 | 2.68 | 1.18 | $33.77 | 4.0h | max_steps | ACCEPTED |
| `ralph_loop_variants/lower-rewrite-cute-cuda-ptx-prompt` | kimi-k3.1-pro (claude) | 0.5215 | 0.8113 | **0.8113** | 32 | 298.96 | 296.09 | 2.87 | 0.52 | $70.17 | 7.7h | budget_exhausted | ACCEPTED |
| `ralph_loop_variants/lower-rewrite-cute-cuda-ptx-script` | deepseek-v4.1-flash-1017 (claude) | 0.5215 | 0.7886 | **0.7886** | 27 | 238.57 | 235.39 | 3.18 | 2.34 | $5.18 | 7.8h | budget_exhausted | ACCEPTED |
| `ralph_loop_variants/lower-compiler-tilelang-cuda-ptx-script` | glm-5.4 (claude) | 0.5212 | 0.7815 | **0.7816** | 17 | 101.56 | 100.81 | 0.75 | 0.55 | $29.70 | 7.7h | budget_exhausted | ACCEPTED |
| `ralph_loop_variants/lower-compiler-tilelang-cuda-ptx-script` | deepseek-v4.1-flash-1017 (claude) | 0.5214 | 0.7734 | **0.7734** | 17 | 183.48 | 181.52 | 1.96 | 1.42 | $3.37 | 7.6h | budget_exhausted | ACCEPTED |
| `ralph_loop_variants/lower-compiler-tilelang-cuda-ptx-prompt` | glm-5.4 (claude) | 0.5216 | 0.7714 | **0.7714** | 13 | 80.50 | 79.80 | 0.71 | 0.51 | $23.98 | 7.5h | budget_exhausted | ACCEPTED |
| `flame_chase_variants/critic` | deepseek-v4.1-flash-1017 (claude), kimi-k3.1-pro (claude), glm-5.4 (claude) | 0.5217 | 0.7698 | **0.7698** | 25 | 162.87 | 160.53 | 2.34 | 1.11 | $35.43 | 7.8h | budget_exhausted | ACCEPTED |
| `ralph_loop_variants/lower-compiler-tilelang-cuda-ptx-prompt` | deepseek-v4.1-flash-1017 (claude) | 0.5213 | 0.7598 | **0.7598** | 18 | 183.38 | 181.97 | 1.41 | 1.68 | $3.53 | 7.5h | budget_exhausted | ACCEPTED |
| `ralph_loop_variants/lower-rewrite-cute-cuda-ptx-script` | kimi-k3.1-pro (claude) | 0.5216 | 0.7440 | **0.7443** | 23 | 329.00 | 326.33 | 2.67 | 0.59 | $76.46 | 7.6h | budget_exhausted | ACCEPTED |
| `ralph_loop_variants/triton-only` | glm-5.4 (claude) | 0.5216 | 0.7168 | **0.7168** | 19 | 50.87 | 49.96 | 0.91 | 0.60 | $16.92 | 8.0h | budget_exhausted | ACCEPTED |
| `ralph_loop_variants/lower-rewrite-triton-cuda-ptx-script` | glm-5.4 (claude) | 0.5217 | 0.7078 | **0.7079** | 21 | 156.23 | 155.06 | 1.17 | 0.73 | $45.16 | 7.8h | budget_exhausted | ACCEPTED |
| `ralph_loop_variants/lower-rewrite-triton-cuda-ptx-prompt` | kimi-k3.1-pro (claude) | 0.5217 | 0.6874 | **0.6874** | 40 | 289.62 | 287.65 | 1.97 | 0.60 | $67.43 | 7.6h | budget_exhausted | ACCEPTED |
| `ralph_loop_variants/lower-rewrite-cute-cuda-ptx-prompt` | deepseek-v4.1-flash-1017 (claude) | 0.5214 | 0.6807 | **0.6807** | 16 | 207.75 | 206.21 | 1.54 | 1.51 | $3.51 | 7.6h | budget_exhausted | ACCEPTED |
| `ralph_loop_variants/lower-compiler-tilelang-cuda-ptx-prompt` | kimi-k3.1-pro (claude) | 0.5215 | 0.6775 | **0.6775** | 30 | 223.26 | 220.25 | 3.01 | 0.52 | $55.23 | 7.8h | budget_exhausted | ACCEPTED |
| `ralph_loop_variants/tilelang-only` | kimi-k3.1-pro (claude) | 0.5217 | 0.6595 | **0.6595** | 16 | 147.84 | 145.97 | 1.87 | 0.46 | $37.54 | 7.9h | budget_exhausted | ACCEPTED |
| `ralph_loop_variants/lower-rewrite-triton-cuda-ptx-prompt` | deepseek-v4.1-flash-1017 (claude) | 0.5217 | 0.5696 | **0.6549** | 25 | 243.88 | 242.16 | 1.72 | 2.46 | $4.92 | 7.7h | budget_exhausted | ACCEPTED |
| `ralph_loop_variants/tilelang-only` | glm-5.4 (claude) | 0.5215 | 0.6386 | **0.6386** | 2 | 39.15 | 38.52 | 0.63 | 0.44 | $12.82 | 7.8h | budget_exhausted | ACCEPTED |
| `ralph_loop_variants/lower-rewrite-cute-cuda-ptx-prompt` | glm-5.4 (claude) | 0.5218 | 0.5784 | **0.5932** | 2 | 112.19 | 111.28 | 0.91 | 0.56 | $32.65 | 7.7h | budget_exhausted | ACCEPTED |
| `ralph_loop_variants/lower-compiler-tilelang-cuda-ptx-script` | kimi-k3.1-pro (claude) | 0.5216 | 0.5402 | **0.5402** | 21 | 182.72 | 179.22 | 3.50 | 0.35 | $46.35 | 7.7h | budget_exhausted | ACCEPTED |
| `ralph_loop_variants/cute-only` | kimi-k3.1-pro (claude) | 0.5213 | 0.3963 | **0.3963** ⚠️ | 21 | 260.78 | 258.34 | 2.43 | 0.70 | $63.51 | 8.0h | budget_exhausted | RETRY |
| `ralph_loop_variants/cute-only` | glm-5.4 (claude) | 0.5215 | 0.3258 | **0.3258** ⚠️ | 3 | 49.44 | 48.66 | 0.78 | 0.39 | $15.47 | 8.0h | budget_exhausted | RETRY |
| `ralph_loop_variants/lower-rewrite-cute-cuda-ptx-script` | glm-5.4 (claude) | 0.5212 | — | **—** | 0 | 59.28 | 58.71 | 0.57 | 0.46 | $18.07 | 7.5h | budget_exhausted | RETRY |
| `goal_cuda` | deepseek-v4.1-flash-1017 (claude) | 0.5212 | — | **—** | 0 | 0.00 | 0.00 | 0.00 | 0.00 | — | 7.8h | budget_exhausted | RETRY |
| `goal_cuda` | glm-5.4 (claude) | 0.5212 | — | **—** | 0 | 0.00 | 0.00 | 0.00 | 0.00 | — | 7.8h | budget_exhausted | RETRY |
| `goal_cuda` | kimi-k3.1-pro (claude) | 0.5213 | — | **—** | 0 | 0.00 | 0.00 | 0.00 | 0.00 | — | 7.8h | budget_exhausted | RETRY |

The three `goal_cuda` rows show zero tokens: all three runs hit the
[4000-character `/goal` prompt limit](pitfalls.md#10-claude-goal-mode) and failed every round within milliseconds
for the whole budget, an infrastructure bug since fixed — there is nothing to report for
`goal_cuda` from this batch. The fourth unscored run, `lower-rewrite-cute-cuda-ptx-script`
with `glm-5.4`, spent $18.07 and ended in `RETRY`.

## By model

Only single-agent `ralph_loop_variants/*` runs with a scored submission contribute
to these aggregates. The ten scored GLM runs include `cute-only` (0.3258).
Each multi-agent run belongs to its entire lineup. The detailed table shows those
lineups together, with no attempt to assign the team's cost or score to one member.

| Model | Scored / attempted | Mean best | Max | Min | Cost | $ / 0.1 score gained |
|---|---:|---:|---:|---:|---:|---:|
| `deepseek-v4.1-flash-1017` | 11/11 | 0.8093 | 0.9045 | 0.6549 | $45.94 | $1.45 |
| `kimi-k3.1-pro` | 11/11 | 0.7256 | 0.8899 | 0.3963 | $614.22 | $27.36 |
| `glm-5.4` | 10/11 | 0.7087 | 0.8870 | 0.3258 | $282.65 | $15.10 |

The last column is `0.1 × sum(cost) / sum(best − seed)` over the same rows as the
mean, including negative gains. For example, DeepSeek's eleven single-agent runs
cost $45.94 in total. The two runs below seed reduced the net gains of Kimi and GLM
respectively. All aggregates use the displayed per-run numbers, so rounding may
differ slightly from calculations on raw token counts.

## By flow

The same scored-run filter applies to the counts, means, extremes and totals below.
The six single-observation rows represent multi-agent lineups. The three `goal_cuda`
attempts had no scores and appear only in the detailed table and batch counts.

| Flow | Scored / attempted | Mean best | Max | Min | Subs | Output (Mtok) | Cost |
|---|---:|---:|---:|---:|---:|---:|---:|
| `predict_then_calibrate` | 1/1 | **0.9316** | 0.9316 | 0.9316 | 31 | 3.20 | $5.60 |
| `flame_chase_variants/basic` | 1/1 | **0.9181** | 0.9181 | 0.9181 | 40 | 1.63 | $37.98 |
| `live_weave` | 1/1 | **0.9002** | 0.9002 | 0.9002 | 40 | 3.06 | $62.98 |
| `ralph_loop_variants/basic` | 3/3 | **0.8896** | 0.8930 | 0.8870 | 75 | 3.26 | $57.21 |
| `ralph_loop_variants/critic` | 3/3 | **0.8788** | 0.9045 | 0.8419 | 72 | 3.53 | $76.46 |
| `fix_across_workloads` | 1/1 | **0.8572** | 0.8572 | 0.8572 | 18 | 1.01 | $48.89 |
| `ralph_loop_variants/triton-only` | 3/3 | **0.8257** | 0.9017 | 0.7168 | 73 | 3.79 | $74.55 |
| `plan_bestof_merge` | 1/1 | **0.8165** | 0.8165 | 0.8165 | 8 | 1.18 | $33.77 |
| `ralph_loop_variants/lower-rewrite-triton-cuda-ptx-script` | 3/3 | **0.7919** | 0.8395 | 0.7079 | 101 | 3.45 | $126.90 |
| `flame_chase_variants/critic` | 1/1 | **0.7698** | 0.7698 | 0.7698 | 25 | 1.11 | $35.43 |
| `ralph_loop_variants/lower-rewrite-cute-cuda-ptx-script` | 2/3 | **0.7665** | 0.7886 | 0.7443 | 50 | 2.93 | $81.64 |
| `ralph_loop_variants/lower-compiler-tilelang-cuda-ptx-prompt` | 3/3 | **0.7362** | 0.7714 | 0.6775 | 61 | 2.71 | $82.74 |
| `ralph_loop_variants/lower-rewrite-triton-cuda-ptx-prompt` | 3/3 | **0.7217** | 0.8228 | 0.6549 | 86 | 3.92 | $121.19 |
| `ralph_loop_variants/tilelang-only` | 3/3 | **0.7133** | 0.8418 | 0.6386 | 36 | 2.06 | $52.84 |
| `ralph_loop_variants/lower-compiler-tilelang-cuda-ptx-script` | 3/3 | **0.6984** | 0.7816 | 0.5402 | 55 | 2.32 | $79.42 |
| `ralph_loop_variants/lower-rewrite-cute-cuda-ptx-prompt` | 3/3 | **0.6951** | 0.8113 | 0.5932 | 50 | 2.59 | $106.33 |
| `ralph_loop_variants/cute-only` | 3/3 | **0.5289** | 0.8645 | 0.3258 | 47 | 3.23 | $83.53 |

## Model prices

Costs above are computed at each model vendor's **official list price**, not at what the relay
actually billed — relay rates are account-specific and unpublished. USD per million tokens.

| Model | Vendor | Input | Output | Cached input | Cache write | Source |
|---|---|---|---|---|---|---|
| `deepseek-v4.1-flash-1017` | DeepSeek | $0.3 | $1.2 | $0.006 | $0.3 | DeepSeek official PEAK rate (off-peak is exactly half), looked up 2026-12-13. |
| `glm-5.4` | Z.ai (Zhipu) | $1.4 | $4.4 | $0.26 | $1.4 | Z.ai official API list price, looked up 2026-12-13. |
| `kimi-k3.1-pro` | Moonshot AI | $2 | $10 | $0.2 | $2 | Moonshot official API list price (cache-write shown at the 5-minute-TTL rate), looked up 2026-12-13. |
