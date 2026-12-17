# Example custom op: scale + bias with a custom evaluation script (speedup mode)

- No `baseline.py` and no `timings.csv`: the baseline falls back to the torch reference,
  timed once per task, and there are no SOL times, so the task is scored by speedup over
  that baseline (1.0 = on par).
- `eval.py` replaces the stock `sol-execbench` evaluator; it documents the command-line and
  trace contract a custom evaluator must follow.
