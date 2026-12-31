# BF16 RMSNorm on Ascend 910C

Select `Custom/npu_rmsnorm` in `run.yaml`. To check the files from the repository root,
run `hiker op check ops/Custom/npu_rmsnorm`. Use an eval image with CANN, PyTorch
and `torch_npu` and set `HIKER_ACCEL=ascend` to force the backend if needed.

The four workloads match [the RMSNorm example](../../Examples/rmsnorm/).
The reference accumulates in FP32 and returns BF16. The evaluator runs on `npu:0`
inside the single-device container. It checks shape, dtype, device and values
(`atol=rtol=0.02`) and takes the median elapsed time with `torch.npu.synchronize()`
after each call. Hiker measures the reference once per task and freezes the
baseline in `task/baseline_measured.csv`.

## Bandwidth estimate for sol_score

The estimate counts one BF16 input read and one BF16 output write, assuming the
weight vector stays cached. For decimal GB/s, `sol_ms = 4 * rows * hidden / (GB_s * 1e6)`.

On a 910C (`Ascend910_9382`), synchronized `b.copy_(a)` on two FP32 buffers of
64 × 2^20, 128 × 2^20 and 256 × 2^20 elements reached 1176.97, 1218.15
and 1256.83 GB/s. Each size used 10 warmups and the median of 30 copies.
The largest transfer moved 2,147,483,648 bytes in 1.708645 ms. Using its
bandwidth gives the following estimates in `timings.csv`.

| Rows × hidden | Bytes | SOL (ms) |
|---|---:|---:|
| 4096 × 4096 | 67,108,864 | 0.053395153 |
| 16384 × 4096 | 268,435,456 | 0.213580613 |
| 8192 × 8192 | 268,435,456 | 0.213580613 |
| 32768 × 2048 | 268,435,456 | 0.213580613 |

## Verification

With `HIKER_EXEC=docker` and the repository benchmark config (seed 200, 10 warmups,
50 iterations), `Launcher.prepare_baseline` froze all four rows. `Launcher.seed_eval`
passed 4/4 with mean score 0.4954 and geometric mean latency 1.347660 ms.
The seed derives from the reference. A negative test returned zeros, an extra
dimension, FP32 and NaN on successive workloads. All four were rejected.
A quick evaluation of only the third workload preserved its UUID and passed.
