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
| `container_env(index)` / `host_env(index)` | the visible-devices variable inside the container (usually renamed to 0; Ascend keeps the host index) / for a host process (`direct` backend) |
| `cli`, `visible_devices_env`, `verified` | the management CLI that signals the vendor, the env var name, whether it has been run on hardware |
| `occupied_mb`, `profilers`, `dev_caps`, `agent_runtime` | vendor knobs: idle memory threshold for `CardInfo.occupied`, profiler binaries staying on the dev image, extra dev-container flags, agent-container `--runtime` |

`CardInfo.occupied` (a process on the card, or more than `occupied_mb` MiB in use; 1 GiB on
NVIDIA, 6 GiB on Ascend where idle dies keep ~3 GiB) drives the `NOT_OCCUPIED` policy.

## Backends

| `HIKER_ACCEL` | Vendor | CLI | Visible-devices variable | Status |
|---|---|---|---|---|
| `nvidia` | NVIDIA | `nvidia-smi` | `CUDA_VISIBLE_DEVICES` | **verified** end to end on SM100 GPUs |
| `ascend` | Huawei Ascend NPU | `npu-smi` | `ASCEND_VISIBLE_DEVICES` | **verified** on 910C (16 logical dies) |
| `hygon` | Hygon DCU | `hy-smi` | `HIP_VISIBLE_DEVICES` | **verified** on BW1101 (7 HCUs) |
| `moore` | Moore Threads | `mthreads-gmi` | `MUSA_VISIBLE_DEVICES` | static tests only |
| `metax` | MetaX | `mx-smi` | `CUDA_VISIBLE_DEVICES` (MACA) | static tests only |

The backends still marked `static tests only` parse the vendors' documented table/CSV output
and emit the documented container flags (the Moore Threads container runtime, MetaX device
nodes). They are covered by `tests/test_accel.py` with recorded output, but **have not been
run on hardware**: treat them as adapter stubs and verify the parsers and docker flags on a
real machine first.

## Detection

`accel.detect()` (cached per process):

1. `HIKER_ACCEL=<name>` forces a backend; an unknown name is an error.
2. Otherwise, in registration order, the first backend whose CLI is on `PATH` **and** reports at
   least one card.
3. Otherwise NVIDIA, so a misconfigured host behaves exactly as before (an empty card list:
   every lease waits and times out visibly).

`hiker-gpud` and the launcher detect independently, at startup. The test suite pins
`HIKER_ACCEL=nvidia` (`tests/conftest.py`) so no test ever probes a vendor CLI.

## Porting and running on non-NVIDIA hardware

Three steps take hiker from a bare accelerator host to a running optimization loop: hardware
adaptation, the task definition, and the run itself. Every CUDA assumption is a class
attribute or method on `AccelBackend`; check it on the real host before changing code.

### Step 1. Hardware and runtime adaptation

**Inspect the hardware and host first.** Verify these six facts on the target machine:

1. **Management CLI and device topology.** Which command prints card state (`npu-smi`,
   `hy-smi`, `mthreads-gmi`, `mx-smi`); is one physical card one logical device or several
   dies (`Chip`/`Phy-ID`)? What is the process-table layout and which key (card, die, Phy-ID)
   does a row attach to? Number logical indices `0..N-1` in table order.
2. **Idle memory baseline.** If the driver keeps memory allocated on an idle card and usage
   exceeds 1 GiB, raise `occupied_mb` (`CardInfo.occupied`) so idle cards are not "busy".
3. **Container device passthrough and permissions.** Which `--runtime` and `--device` nodes
   expose one card, and can a non-root container user still see it? If not, append
   `--group-add <gid>` (from `os.stat(node).st_gid`) in `docker_device_args(index)`; add
   only management nodes that exist on the host.
4. **Container-side device numbering.** Does the runtime renumber the single exposed card
   to 0? If not, override `container_env(index)` to pass the host index instead of `"0"`,
   and override `host_env(index)` accordingly.
5. **Host `dockerd` constraints.** If the default runtime is the vendor runtime, set
   `agent_runtime = "runc"` so the GPU-less agent container still starts. If the platform
   dockerd rejects capability settings, set `dev_caps = ()` (or `HIKER_DEV_CAP_ADD=0`);
   dev containers remain root and profiling works without `SYS_ADMIN`.
6. **Profiler binaries.** List profilers whose wrapped commands must stay on the agent/dev
   image (`profilers = (...)`), for `runner.is_profiler()` and eval-command detection.

On the host, these read-only commands answer most of the six:

```bash
npu-smi info                                # or hy-smi / mthreads-gmi / mx-smi
ls -l /dev/<device-node>*                   # node names and group ownership -> --group-add?
docker info | grep -i runtime               # default + registered runtimes -> agent_runtime
```

**Verify or add the backend.** Run the checks above against real output for the built-in
stubs (`moore`, `metax`) and fix the parser or flags where they diverge. To add a
vendor, subclass `AccelBackend` in `src/hiker/gpu_runner/accel.py`:

1. Set `name`, `vendor`, `cli`, `visible_devices_env`, `verified`, and the knobs from the
   inspection (`occupied_mb`, `profilers`, `dev_caps`, `agent_runtime`).
2. Implement `query()` and `describe()` on `_run()` (returns `""` on failure, never raises);
   keep parsing in static methods so it is testable on recorded output.
3. Implement `docker_device_args(index)`; override `container_env(index)` / `host_env(index)`
   when the runtime does not renumber.
4. Register the class in `BACKENDS` (registration order = detection order).
5. Add pass-through env vars to `runner.ENV_ALLOW`.
6. Add recorded CLI output and parser tests to `tests/test_accel.py`, including the process
   table and any multi-die layout.

**Prepare images and optional skills.**

- **Images.** Build (or select) agent and eval images for the hardware stack and point hiker
  at them with `HIKER_AGENT_IMAGE` / `HIKER_EVAL_IMAGE` (see [images.md](images.md)). The
  agent image needs no pre-installed `hiker`: `_SETUP` writes the `/usr/local/bin/hiker` shim
  at container start. `dev` exec containers use `--user 0:0 --entrypoint /bin/bash`, bypassing
  the image's `ENTRYPOINT`, so the hardware SDK environment (`PATH`, `LD_LIBRARY_PATH`, ...)
  must come from the image's `ENV` or `BASH_ENV` (e.g. CANN's `BASH_ENV=/etc/cann-env.sh`).
  `eval` containers keep the image's default user and `ENTRYPOINT`; a non-root default user
  needs the device nodes reachable via `--group-add` or node permissions.
- **Skills.** Put hardware-specific optimization and profiling knowledge in
  `skills/<name>/SKILL.md`; it is discovered and mounted read-only automatically (see
  [running.md](running.md#skills)).

**Hardware smoke test.** Two stages, stopping if a stage fails:

```bash
# 1. Detection and occupancy threshold: indices, memory, occupied flag.
hiker gpus

# 2. One-card isolation and permissions, through the daemon (dev and eval paths);
#    use a card with index > 0 so a runtime that renumbers to 0 is not masked by card 0.
hiker-gpud --socket /tmp/hiker-gpu/gpu.sock --allow <lab>/runs --gpus 3
HIKER_GPU_SOCKET=/tmp/hiker-gpu/gpu.sock hiker gpu-run -o $PWD/out.txt python3 -c \
  "import os, torch; ...; print(os.environ.get('<VISIBLE_ENV>'), torch.cuda.device_count())"
```

Use the stack's own device count (`torch.cuda.device_count()` / `torch.npu.device_count()`).
Run the probe through both the dev path (root entrypoint) and the eval path (eval image, its
possibly non-root default user) on one `index > 0` card: both must print `device_count == 1`.
Never put `--` before `hiker gpu-run`'s command: `cmd` is `argparse.REMAINDER`, so `--` becomes
the command itself (`rc=127`).

### Step 2. Build and validate the task

Non-CUDA stacks do not depend on SOL-ExecBench. Use the standard `custom_op` format with its
own `eval.py`; the full schema, tolerance, baseline and scoring rules are in
[custom_ops.md](custom_ops.md). Ops live under `<ops_root>/<Category>/<op_name>/` (`<repo>/ops`
by default; `HIKER_OPS_ROOT` moves the tree); `L1`, `L2`, `Quant` and `FlashInfer-Bench` are
reserved SOL-ExecBench categories.

```
<ops_root>/<Category>/<op_name>/
├─ definition.json   required  name, axes, inputs, outputs, custom_inputs_entrypoint
├─ reference.py      required  run(...) + get_inputs(axes, device)
├─ workload.jsonl    required  one JSON object per line: uuid, axes, inputs, tolerance
├─ eval.py           required on non-CUDA  self-contained evaluator (no network, read-only problem dir)
├─ timings.csv       optional  workload,baseline_ms,sol_ms; all sol_ms -> sol_score, else speedup
└─ baseline.py       optional  hidden baseline, never exposed to the agent
```

> **TODO (workload capture):** Document how to capture and curate `workload.jsonl` cases from target models or serving traces.

**Custom `eval.py` contract.** Called in the eval container on one card, no network,
`task/problem/` read-only, like stock `sol-execbench`:

```
python3 eval.py <problem_dir> --solution <solution.json> --config <config.json> \
                --timeout <seconds> -o <traces.jsonl>
```

```json
{"workload": {"uuid": "...", "axes": {...}},
 "evaluation": {"status": "PASSED", "performance": {"latency_ms": 0.123}}}
```

A workload is scored only if `status == "PASSED"` and `latency_ms > 0`. Evaluate exactly the
given `workload.jsonl` subset (quick selftests, A/B retests) and keep each line's `uuid`.

**Validate.** `hiker op init ~/my_op --name my_op` scaffolds a valid op; `hiker op check
<op_dir>` reports structure, baseline, metric and evaluator; `hiker op list` lists ops.

### Step 3. Launch kernel optimization

**Environment variables.**

| Environment variable | Effect |
|---|---|
| `HIKER_ACCEL` | force a backend (`nvidia` / `ascend` / ...); also injected into non-NVIDIA agent containers |
| `HIKER_AGENT_IMAGE` / `HIKER_EVAL_IMAGE` | agent-workspace/dev image and evaluation image |
| `HIKER_OPS_ROOT` | custom-op directory (default `<repo>/ops`) |
| `HIKER_AGENT_RUNTIME` | overrides `agent_runtime` for the agent container (`--runtime <rt>`) |
| `HIKER_AGENT_DNS` | `--dns <dns-ip>` for the agent container when the host resolver is unreachable from the bridge; unset by default |
| `HIKER_AGENT_PROXY` | outbound HTTP/HTTPS proxy URL injected into the agent container when the host needs a proxy to reach model APIs |
| `HIKER_DEV_CAP_ADD` | `0` disables the backend's `dev_caps` in dev exec containers |
| `HIKER_GPU_SOCKET` / `HIKER_GPU_SOCK_DIR` | for a non-default socket directory (e.g. parallel daemons) set **both**: the first is read by host-side seed/official eval, the second is mounted into the agent container at `/var/run/hiker`; setting only the first makes in-container `selftest`/`gpu-run` connect to `/tmp/hiker-gpu` and fail with `cwd is not under an allowed root` |

**Prepare a run directory.** Minimal `run.yaml` (full schema in [run_config.md](run_config.md)):

```yaml
select: {operators: [<Category>/<op_name>], budget: 1h}
flow:
  name: flame_chase_variants/basic
  agent_defaults: {driver: claude}
  agents: [{name: runner, driver: claude, model: <model>, api_key_env: <KEY>}]
gpu:  {policy: LEAST_OCCUPIED, gpus: [3]}
eval: {abab: false, pin_gpu: true}
seed_eval: true
```

`secrets.env` (mode 600) in the run directory holds the variable named by `api_key_env`. For a
non-CUDA `eval.py`, keep `abab: false` and `seed_eval: true`: the seed evaluation verifies
`reference.py` passes every workload (speedup ~1.0) before any agent starts.

**Start daemon and run.**

```bash
export HIKER_ACCEL=ascend HIKER_AGENT_IMAGE=<agent-image> HIKER_EVAL_IMAGE=<eval-image>
export HIKER_OPS_ROOT=<ops-root> HIKER_GPU_SOCKET=/tmp/hiker-gpu/gpu.sock
export HIKER_GPU_SOCK_DIR=/tmp/hiker-gpu    # directory of HIKER_GPU_SOCKET
hiker-gpud --socket "$HIKER_GPU_SOCKET" --allow <lab>/runs --gpus 3 &
hiker run <run_dir>
```

**Monitor and verify.** Healthy-loop checkpoints: `launcher.log` (seed score, attempt start),
`broker.log` (official evaluation), `tasks/<task>/ledger/{selftest,submissions}.csv`,
`summary.tsv`.

## Verified examples

### Huawei Ascend 910C

- Hardware: 8 NPUs x 2 dies = 16 logical devices numbered by `Phy-ID` in table order
  (`npu-smi info` 25.5.0), process rows keyed on `(NPU, Chip)`, idle dies ~3 GiB ->
  `occupied_mb = 6144`.
- Runtime: `--runtime ascend --device /dev/davinci<N>` + management nodes + `--group-add
  <davinci gid>`; `ASCEND_VISIBLE_DEVICES=<host_index>` (no renumbering, `device_count == 1`);
  `agent_runtime = "runc"`; `dev_caps = ()`; `profilers = ("msprof", "msopprof")`.
- Task: custom op with self-contained `eval.py` and `timings.csv` baseline (metric `speedup`);
  `seed_eval: true` passes 24/24 at ~1.0, and a full run reaches an improved, gate-accepted
  score end to end on the 910C host.

### Hygon DCU BW1101

- Hardware: BW1101 (7 HCUs x 144 GiB, DTK 26.10); `hy-smi --csv` reports memory in MiB
  rather than bytes.
- Runtime: `--runtime dcu -e DCU_VISIBLE_DEVICES=<N> --user 0:0`; root is required because the
  C-3000 KFD driver returns `HSA_STATUS_ERROR_OUT_OF_RESOURCES` for non-root containers. The
  `dcu` runtime renumbers the single visible card to 0, so the container sees
  `HIP_VISIBLE_DEVICES=0`; `agent_runtime = "runc"`; `dev_caps = ("--cap-add", "SYS_ADMIN")`;
  `profilers = ("hipprof", "rocprof", "rocprofv2")`.
- Images: non-root agent images whose `/usr/local/bin` is not writable are handled
  automatically by `create()`'s `docker exec -u 0:0` hiker shim fallback.
- End-to-end: verified on `Examples/scale_bias_eval` (`seed_eval: true` 2/2 at ~1.0,
  multi-hour runs reaching gate-accepted speedups end to end on the BW1101 host).
