# Example custom op: RMSNorm (sol_score mode)

- `baseline.py` (a Triton kernel) is the speedup anchor; hiker times it once per task.
- `timings.csv` gives `sol_ms` for each workload by dividing bytes moved by an assumed
  HBM bandwidth of 8 TB/s. Recompute `sol_ms` if your GPU has a different bandwidth.
  The task uses `sol_score` like SOL-ExecBench.
