# Accelerator backends

hiker's GPU scheduling (`hiker-gpud`, the host-side leases, the exec containers) is written
against a small vendor-neutral interface, `src/hiker/gpu_runner/accel.py`. Each vendor is
one `AccelBackend` subclass; the rest of the scheduler never calls a vendor CLI directly.

## Interface

| Method / attribute | Used for |
|---|---|
| `query() -> [CardInfo]` | the card list for the policies (`policy.candidates()`, `hiker gpus`, lease snapshots): index, free / used / total memory (MiB), utilization %, process count |
| `describe() -> CardModel` | the hardware line of the task brief (SPEC.md): model name, architecture, memory, count |
| `docker_device_args(index)` | `docker create` flags that expose exactly that card to an exec container |
| `container_env(index)` / `host_env(index)` | the visible-devices variable inside the container (always card 0) / for a host process (`direct` backend) |
| `cli`, `visible_devices_env`, `verified` | the management CLI that signals the vendor, the env var name, whether it has been run on hardware |

`CardInfo.occupied` (a process on the card, or more than 1 GiB in use) drives the
`NOT_OCCUPIED` policy, exactly as before.

## Backends

| `HIKER_ACCEL` | Vendor | CLI | Visible-devices variable | Status |
|---|---|---|---|---|
| `nvidia` | NVIDIA | `nvidia-smi` | `CUDA_VISIBLE_DEVICES` | **verified** end to end on SM100 GPUs |
| `ascend` | Huawei Ascend NPU | `npu-smi` | `ASCEND_RT_VISIBLE_DEVICES` | static tests only |
| `hygon` | Hygon DCU | `hy-smi` | `HIP_VISIBLE_DEVICES` | **verified** on BW1101 |
| `moore` | Moore Threads | `mthreads-gmi` | `MUSA_VISIBLE_DEVICES` | static tests only |
| `metax` | MetaX | `mx-smi` | `CUDA_VISIBLE_DEVICES` (MACA) | static tests only |

The non-NVIDIA backends parse the vendors' documented table/CSV output and emit the
documented container flags (Ascend docker runtime devices, ROCm-style `/dev/kfd` + `/dev/dri`,
the Moore Threads container runtime, MetaX device nodes). They are covered by
`tests/test_accel.py` with recorded output, but **have not been run on hardware**: treat them
as adapter stubs and verify the parsers and docker flags on a real machine first. Note that
the evaluation stack itself (SOL-ExecBench, the images in `infra/`) targets CUDA; a non-NVIDIA
deployment also needs its own images and an evaluator that runs on that stack.

Hygon DCU BW1101 real-hardware details are in [`docs/pitfalls.md`](pitfalls.md) §11; the
end-to-end flow reuses `ops/Examples/scale_bias_eval`.

## Detection

`accel.detect()` (cached per process):

1. `HIKER_ACCEL=<name>` forces a backend; an unknown name is an error.
2. Otherwise, in registration order, the first backend whose CLI is on `PATH` **and** reports at
   least one card.
3. Otherwise NVIDIA, so a misconfigured host behaves exactly as before (an empty card list:
   every lease waits and times out visibly).

`hiker-gpud` and the launcher detect independently, at startup. The test suite pins
`HIKER_ACCEL=nvidia` (`tests/conftest.py`) so no test ever probes a vendor CLI.

## Adding a vendor

1. Subclass `AccelBackend` in `accel.py`: set `name`, `vendor`, `cli`, `visible_devices_env`;
   implement `query()`, `describe()` and `docker_device_args()`. Keep parsing in static methods
   so it can be tested on recorded output, and never let a CLI failure raise (`_run()` returns
   `""`). Optional overrides (defaults match NVIDIA): `dev_caps` (extra flags for `dev` exec
   containers) and `agent_runtime` (docker `--runtime` for the agent container; host-side
   `HIKER_AGENT_RUNTIME` overrides it).
2. Register it in `BACKENDS`.
3. Add recorded CLI output and parser tests to `tests/test_accel.py`.
4. Add the variable to `runner.ENV_ALLOW` if callers may pass it through.
