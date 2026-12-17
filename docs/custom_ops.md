# Custom operator tasks

Besides the SOL-ExecBench problems, hiker can run agents on operators you define yourself.
A custom op is a directory in the SOL-ExecBench problem format, plus a few optional files
that tell hiker how to anchor the score and how to evaluate. Without the optional files
everything falls back to sensible defaults, including the stock `sol-execbench` evaluator.

Code: `src/hiker/bench/adapters/sol_execbench/custom_op.py` (format, validation, baseline
resolution), `provider.py` (staging into a task), `evaluator.py` (`prepare_baseline`,
custom evaluator dispatch), `scoring.py` (metrics), `src/hiker/cli/op.py` (CLI).
Tests: `tests/test_custom_op.py`. Examples: `ops/Examples/`.

## 1. Quick start

```bash
hiker op init ~/my_op --name my_op      # scaffold a minimal, valid op
# ... edit definition.json / reference.py / workload.jsonl, optionally add the rest ...
hiker op check ~/my_op                  # validate; prints baseline / metric / evaluator
hiker op add ~/my_op                    # install as task Custom/my_op (copies into ops/Custom/my_op/)
hiker op list
```

Then select it in `run.yaml` like any benchmark task:

```yaml
select:
  operators: [Custom/my_op]           # or: categories: {Custom: {}}
  budget: 2h
```

`hiker op add --category <C> --name <N>` installs under another task id `<C>/<N>`. The
category names of SOL-ExecBench (`L1`, `L2`, `Quant`, `FlashInfer-Bench`) are reserved, so a
task id always resolves to exactly one problem. `HIKER_OPS_ROOT` moves the ops tree
(default `<repo>/ops`).

## 2. Directory format

| File | Required | Contents |
|---|---|---|
| `definition.json` | yes | Interface in the SOL-ExecBench `Definition` schema: `name`, `axes` (`var` / `const` / `expr`), `inputs`, `outputs` (shape as axis names, `null` for scalars; dtype), optional `custom_inputs_entrypoint`, `description`. The `reference` field may be omitted: it is filled in from `reference.py`. |
| `reference.py` | yes | The torch reference. `run(...)` (argument order = `inputs` order) is the ground truth for correctness. The function named by `custom_inputs_entrypoint` (conventionally `get_inputs(axes_and_scalars, device) -> dict`) builds one workload's inputs. |
| `workload.jsonl` | yes | Test cases, one JSON object per line: `uuid` (unique), `axes` (values of the `var` axes), `inputs` (`{"type": "custom"}`, `random`, `scalar` or `safetensors` per input), `tolerance` (see section 5). |
| `baseline.py` | no | A (usually faster) implementation with the same `run(...)` signature. Its measured latency becomes the speedup anchor. **Never shown to the agent.** |
| `timings.csv` | no | Pre-recorded per-workload times: header `workload,baseline_ms,sol_ms`. `workload` is the 1-based line number in `workload.jsonl` or the workload's uuid. Either time may be empty or its column absent. |
| `eval.py` | no | A custom evaluator with the `sol-execbench` command-line and output contract (section 6). Without it the stock `sol-execbench` runs. |

Other files (e.g. a README) are allowed and ignored.

## 3. Baseline and metric

**Baseline per workload**, first match wins:

1. `baseline_ms` recorded in `timings.csv`;
2. `baseline.py`, timed on this machine;
3. the torch reference (`reference.py`), timed on this machine.

Measured baselines are timed **once per task**, on the host, before the agents start (the
launcher calls `SolExecBenchEvaluator.prepare_baseline()` right after materializing the
tasks), with the full-evaluation timing config and only the candidate timed. The result is
frozen in `tasks/<task>/task/baseline_measured.csv` and reused by every later evaluation, so
all scores of a task share one anchor - the same reason SOL-ExecBench ships pre-recorded
baselines. It is re-measured only when the op changes (a fingerprint of `workload.jsonl`,
`baseline.py`, `reference.py` and `eval.py` is stored in the manifest). If the baseline fails
correctness on any workload the run stops: that is a task-definition error.

`hiker eval` on a task without a frozen baseline measures it on demand. A selftest inside
the agent container cannot write `task/` (read-only); in that rare case the numbers are used
for that evaluation only.

**Metric**:

| `sol_ms` present for... | metric | per workload | task `score_mean` |
|---|---|---|---|
| every workload | `sol_score` | `(base - sol) / ((lat - sol) + (base - sol))`: 0.5 = on par, 1.0 = SOL | mean, failures = 0 |
| not every workload | `speedup` | `base / lat`: 1.0 = on par | mean, failures = 0 |

`EvalResult.metric`, the `metric` column of both ledgers and SPEC.md's scoring section all
reflect it, together with `speedup_vs_baseline_geomean`. Never compare `score_mean` across
tasks with different metrics. In `speedup` mode the gate's `eps` is in speedup units, and
run-to-run noise is typically a few percent; raise `gate.eps` if small noise should not count
as an improvement.

`detail.csv`'s `baseline_source` column says where each baseline came from: `csv` (the
SOL-ExecBench table), `recorded`, `baseline.py` or `reference`.

## 4. What the agent sees

At materialize time the op is validated and its agent-visible files (`definition.json` with
the reference inlined, `reference.py`, `workload.jsonl`, `timings.csv`, `eval.py`) are copied
into `tasks/<task>/task/problem/`. That directory is read-only for the agent and is mounted
into the GPU containers like the rest of the task directory, so the mount rules are unchanged.

`baseline.py` stays out of it. The agent container also masks the whole `$LAB/ops` tree, and
the temporary copy used for timing (under `evals/.baseline-*/`) is deleted right after the
measurement, which happens before any agent exists. The SPEC tells the agent that a hidden
baseline implementation was timed.

The starting kernel is derived from `reference.py` exactly as for benchmark tasks
(`get_inputs` stripped), so with the reference as baseline the seed scores about 1.0
(`speedup`) and agents have to beat the torch reference.

## 5. Correctness

With the stock evaluator correctness is SOL-ExecBench's: for each workload, 10 rounds with
fresh inputs; shapes and dtypes must match exactly; element-wise
`|out - ref| <= max_atol + max_rtol * |ref|` with at least `required_matched_ratio` of the
elements passing; optional `max_error_cap`; NaN/Inf and all-zero outputs fail (matching `-inf`
allowed with `allow_negative_inf`). Defaults: `max_atol = max_rtol = 1e-2`, ratio 0.99.

**Spell tolerance keys exactly.** The upstream pydantic model silently ignores unknown keys,
so a typo such as `required_match_ratio` would grade with the default. `hiker op check`
rejects unknown keys.

## 6. Custom evaluation script contract

`eval.py` is called exactly like `sol-execbench`, inside the eval image, on one borrowed GPU,
with no network:

```
python3 eval.py <problem_dir> --solution <solution.json> --config <config.json> \
                --timeout <seconds> -o <traces.jsonl>
```

- `<problem_dir>` contains `definition.json` (reference source under `"reference"`) and
  `workload.jsonl`, possibly a subset (quick selftests, A/B retests): evaluate exactly the
  lines given and keep their `uuid`.
- `<config.json>` has `warmup_runs`, `iterations`, `seed` and `benchmark_reference`.
- `<solution.json>` is the agent's solution (`spec.entry_point`, e.g. `kernel.py::run`,
  relative to the solution file's directory).
- Write one JSON line per workload to `<traces.jsonl>`:

```json
{"workload": {"uuid": "...", "axes": {...}},
 "evaluation": {"status": "PASSED",
                "performance": {"latency_ms": 0.123, "reference_latency_ms": 0.456},
                "environment": {"hardware": "SM100 GPU"}}}
```

A workload is scored only if `status == "PASSED"` and `latency_ms > 0`; any other status
counts as a failure (0). `reference_latency_ms` is optional (diagnostics and the A/B/A/B
jitter check). The script always runs from the task's read-only `task/problem/eval.py`, never
from a copy the agent could edit.

`ops/Examples/scale_bias_eval/eval.py` is a complete, minimal implementation (plain torch,
CUDA-event timing, allclose). It has none of sol-execbench's reward-hack defenses: write a
custom evaluator only for operators the stock one cannot handle.

## 7. Examples

| Example | Shows |
|---|---|
| `ops/Examples/rmsnorm` | Triton `baseline.py` as the anchor, `sol_ms` from an assumed 8 TB/s HBM bandwidth for `sol_score` |
| `ops/Examples/scale_bias_eval` | no timings, torch reference as baseline -> `speedup`; custom `eval.py` |

Both examples passed end-to-end validation on SM100 GPUs, from task preparation and
baseline measurement through seed evaluation, agent rounds, broker evaluation and the gate.
