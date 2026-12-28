# Custom op: KDA linear-attention layer segment on Ascend 910C

- **Operator.** GLM-5.3-Flash KDA layer segment on one TP16 rank: `hidden_states` -> `in_proj`
  -> short causal conv -> gated delta-rule recurrence -> gated RMSNorm -> `o_proj` local
  partial. Shapes and deployed-chain details (MTP 3 spec-verify with `rows = num_spec + 1`,
  local 4 heads, FRACTAL_NZ weights) are in `reference.py`.
- **Workloads.** 24 scored cases in `workload.jsonl` spanning `rows` 1..8, `accepted` 1..rows,
  and `ctx` 1k / 10k / 100k; multi-request buckets and edge cases are checked as gate-only
  workloads inside `eval.py` before any trace is written.
- **Baseline / metric.** `timings.csv` gives a recorded `baseline_ms` for every workload
  (the deployed chain, measured on 910C); `sol_ms` is empty, so the metric is `speedup` over
  baseline (1.0 = on par).
- **Evaluator.** `eval.py` replaces the stock `sol-execbench` evaluator. It uses `torch_npu`
  (`NPUGraph` capture/replay, `torch.npu.Event` timing), checks correctness (eager, graph, and
  delayed-input cases, plus state ownership and weight-immutability checks) against the
  reference chain, and times candidate vs. deployed chain A/B on one die. The state cache is
  embedded in the file, keeping the standard five-file op format.
- **Ascend 910C verified.** 1h run: `speedup` score `1.4226` (24/24 workloads passed);
  6h run: `2.5687` (24/24 passed, `converged`, final latency `0.026047 ms`).
