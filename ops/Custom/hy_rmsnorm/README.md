# BF16 RMSNorm on Hygon DCU

Select `Custom/hy_rmsnorm` in `run.yaml`. To check the files from the repository
root, run `hiker op check ops/Custom/hy_rmsnorm`. Use a DTK-compatible PyTorch
eval image and set `HIKER_ACCEL=hygon` to force the backend if needed.

The four workloads match [the RMSNorm example](../../Examples/rmsnorm/).
The reference accumulates in FP32 and returns BF16. DTK exposes the selected
DCU as `cuda:0` inside the single-device container. The evaluator checks shape,
dtype, device and values (`atol=rtol=0.02`) and takes the median elapsed time
with `torch.cuda.synchronize()` after each call.

## Scoring

By default Hiker measures the reference once on the target card, freezes the
four rows in `task/baseline_measured.csv` and reports `speedup`.

To use `sol_score`, measure the copy bandwidth on an idle DCU before preparing
a task. Run this in the example directory using the target PyTorch environment
with one card visible. It prints a `timings.csv` table for the current workloads.
Save the table in this directory and rerun `hiker op check` to confirm the metric.

```python
import json
import statistics
import time
from pathlib import Path

import torch

n = 256 * 2**20
a = torch.ones(n, dtype=torch.float32, device="cuda:0")
b = torch.empty_like(a)
for _ in range(10):
    b.copy_(a)
torch.cuda.synchronize()
samples = []
for _ in range(30):
    start = time.perf_counter()
    b.copy_(a)
    torch.cuda.synchronize()
    samples.append(time.perf_counter() - start)

bytes_per_second = 2 * n * a.element_size() / statistics.median(samples)
print("workload,baseline_ms,sol_ms")
for i, line in enumerate(Path("workload.jsonl").read_text().splitlines(), 1):
    axes = json.loads(line)["axes"]
    # One BF16 input read and one BF16 output write, with cached weights.
    moved = 4 * axes["rows"] * axes["hidden"]
    print(f"{i},,{1000 * moved / bytes_per_second:.9f}")
```
