# Accelerator backends

hiker's GPU scheduling (`hiker-gpud`, the host-side leases, the exec containers and the
agent workspace container) is written against a vendor-neutral interface. Each vendor is
one `AccelBackend` subclass under `src/hiker/gpu_runner/accel/backends/`; the rest of the
code never tests a backend name or calls a vendor CLI directly.

Layout:

```
src/hiker/gpu_runner/accel/
├── base.py                  # AccelBackend contract, CardInfo, CardModel, helpers
├── __init__.py              # registry, detect(), backend_name/default_image/profilers/...
└── backends/
    ├── __init__.py          # BACKEND_CLASSES -- built-in registration
    ├── _template.py         # copy this to start a new vendor
    ├── nvidia.py
    ├── ascend.py
    ├── hygon.py
    ├── moore.py
    └── metax.py
```

## Interface: what a backend declares

Identity / detection:

| Attribute / method | Used for |
|---|---|
| `name`, `vendor`, `cli` | short id (`HIKER_ACCEL`), human name, management CLI on `PATH` |
| `visible_devices_env`, `extra_visible_env_vars` | env var that pins one card; aliases cleared before it is set |
| `verified`, `is_default` | has it run on hardware? is it the detection fallback (NVIDIA)? |
| `available()` | `cli` exists on `PATH` |
| `query() -> [CardInfo]` | card list for `policy.candidates()`, `hiker gpus`, snapshots: index, free/used/total MiB, util %, process count |
| `describe() -> CardModel` | hardware line for the task brief (SPEC.md): name, arch, memory, count |
| `brief(model) -> (head, note)` | optional architecture heading / note for the SPEC (e.g. SM90/SM100 hints) |
| `occupied_mb` | "occupied" memory threshold in MB (empty Ascend die already uses ~3 GB) |

Containers / image / profiling:

| Attribute / method | Used for |
|---|---|
| `docker_device_args(index)` | `docker create` flags exposing exactly one card to an exec container |
| `container_env(index)` / `host_env(index)` | visible-devices env inside the container / for a `direct` host process |
| `agent_image`, `eval_image` | default workspace / evaluation images; `HIKER_AGENT_IMAGE` / `HIKER_EVAL_IMAGE` still override |
| `profilers` | profiler executables; a profiler-wrapped eval command stays "dev" |
| `agent_runtime` | `--runtime` for the agent workspace container ("" = daemon default; Ascend pins `runc`) |
| `agent_dns` | default `--dns` for the agent container ("" = none; `HIKER_AGENT_DNS` overrides) |
| `requires_bench_env` | whether the agent image needs `FLASHINFER_TRACE_DIR` + the benchmark mount |
| `supports_cap_add` | whether the dev container may get `--cap-add SYS_ADMIN` (`HIKER_DEV_CAP_ADD=0` still turns it off) |
| `skills` | vendor skill directory names under `skills/`; other vendors' skills are hidden |
| `skill_sources` | extra host skill directories (each with `SKILL.md`) mounted as skills |
| `extra_env` | extra env var names allowed through into exec containers |

## Backends

| `HIKER_ACCEL` | Vendor | CLI | Visible-devices variable | Status |
|---|---|---|---|---|
| `nvidia` | NVIDIA | `nvidia-smi` | `CUDA_VISIBLE_DEVICES` | **verified** end to end on SM100 GPUs |
| `ascend` | Huawei Ascend NPU | `npu-smi` | `ASCEND_VISIBLE_DEVICES` | **verified** on 910C (8 NPU × 2 dies, `npu-smi 25.5.0`) |
| `hygon` | Hygon DCU | `hy-smi` | `HIP_VISIBLE_DEVICES` | static tests only |
| `moore` | Moore Threads | `mthreads-gmi` | `MUSA_VISIBLE_DEVICES` | static tests only |
| `metax` | MetaX | `mx-smi` | `CUDA_VISIBLE_DEVICES` (MACA) | static tests only |

Non-NVIDIA backends parse the vendors' documented table/CSV output and emit the documented
container flags. `tests/test_accel.py` covers them with recorded output; unless marked
verified they are **adapter stubs** — verify the parsers and docker flags on a real machine
first. The evaluation stack (SOL-ExecBench images in `infra/`) targets CUDA; another
deployment also needs its own `agent_image` / `eval_image` (and a benchmark/evaluator that
runs on that stack).

## Detection

`accel.detect()` (cached per process):

1. `HIKER_ACCEL=<name>` forces a backend; an unknown name is an error.
2. Otherwise, in `BACKEND_CLASSES` order, the first backend whose CLI is on `PATH` **and**
   reports at least one card.
3. Otherwise the backend with `is_default = True` (NVIDIA), so a misconfigured host behaves
   exactly as before: an empty card list, which makes every lease wait and time out visibly.

`hiker-gpud` and the launcher detect independently, at startup. The test suite pins
`HIKER_ACCEL=nvidia` (`tests/conftest.py`) so no test ever probes a vendor CLI.

## Adding a vendor: registration checklist

**Preferred: external plugin (no repo edit).** Drop a single ``<name>.py`` into
``~/.config/hiker/accel.d/`` or ``/etc/hiker/accel.d/`` (or any directory listed in
``HIKER_ACCEL_PLUGIN_DIR``). It must define an ``AccelBackend`` subclass with a non-empty
``name``; classes defined in the module are registered automatically (or call
``register_backend(MyBackend)`` explicitly). Plugin directories are mounted read-only into
agent and exec containers with ``HIKER_ACCEL_PLUGIN_DIR`` set, so the host and the container
load the same plugins. See ``docs/hardware_plugin.md`` for a worked example.

**In-repo alternative.** Copy ``src/hiker/gpu_runner/accel/backends/_template.py`` to
``backends/<name>.py`` and add the class to ``BACKEND_CLASSES`` in ``backends/__init__.py``
(that order is also auto-detection order).

1. **Identity / detection**
   - `name` (unique, used by `HIKER_ACCEL`), `vendor`, `cli`
   - `visible_devices_env`, `extra_visible_env_vars`
   - `verified` (`True` only after real-hardware verification), `is_default` (leave `False`)
2. **Card query / describe**
   - `query()` → `[CardInfo]` (index, free/used/total MiB, util %, n_procs, occupied_mb)
   - `describe()` → `CardModel(name, arch, mem_gb, count)` or `None`
   - keep parsing in static/class methods so recorded CLI output can be unit-tested;
     CLI failures must return `[]` / `None`, never raise (use `run_cli`)
   - `brief(model)` if the task brief should carry architecture hints
   - `occupied_mb` if an idle card holds non-trivial baseline memory
3. **Containers / env**
   - `docker_device_args(index)` — expose exactly one card; management nodes / group-add
   - `container_env(index)` / `host_env(index)` — override if the runtime does not renumber
     visible devices or needs additional aliases
   - `extra_env` — runtime / allocator / collective / visible-device alias variables that
     exec containers may receive (appended to `runner.ENV_ALLOW` automatically)
4. **Images / profiling**
   - `agent_image`, `eval_image` (pinned tags, not `latest`)
   - `profilers` — profiler CLI names on that stack
5. **Agent workspace container**
   - `agent_runtime` — `--runtime` for the agent container ("" = daemon default)
   - `agent_dns` — default `--dns` when the host bridge cannot resolve names
   - `requires_bench_env` — `False` if the images do not depend on SOL-ExecBench
   - `supports_cap_add` — `False` if the host docker daemon rejects capabilities
   - `skills` — directory names under repo `skills/` for this vendor
   - `skill_sources` — extra host skill directories (each with `SKILL.md`) for external plugins
6. **Tests**
   - recorded CLI output + parser assertions in `tests/test_accel.py`
   - image / profiler / container argv / skills assertions in `tests/test_accel_adaptation.py`
   - `tests/conftest.py` pins `HIKER_ACCEL=nvidia`; force `HIKER_ACCEL=<name>` in tests that
     need the new backend
7. **Hardware verification** (before flipping `verified = True`)
   - `HIKER_ACCEL=<name> hiker gpus` shows every card with sane free/used/util/procs
   - `hiker gpu-run` inside the container sees **one** device (`device_count() == 1`) and the
     right visible-device variable
   - dev container starts (capability/runtime flags accepted), eval container starts on the
     eval image
   - agent workspace container starts: `hiker` command available, vendor skills mounted,
     `HIKER_ACCEL` present, other vendors' skills hidden

A backend that declares fewer than these fields will still import; the missing pieces show
up as an empty image tag, no profiler recognition, an empty card list, or a default runtime /
DNS — check the launched `docker` argv and `hiker gpus` first.

## Worked example

See `docs/adaptation_guide.md` and the Ascend plugin example
`src/hiker/gpu_runner/accel/backends/_example_ascend.json`.
