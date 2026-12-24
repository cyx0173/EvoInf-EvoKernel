# Porting Guide: Hardware Layer, Containers, and Task Standard (v2)

A usage guide for hardware vendors and task authors, in three parts:

1. **Hardware layer adaptation**: how to implement an `AccelBackend` for a new card,
   and how JSON specs are turned into external plugin `.py` files and registered.
2. **Agent and judger containers**: how container configuration is driven by
   backend fields (image, devices, env, mounts, privileges, skills, plugins).
3. **Task standard**: how any task is packaged in the framework's standard
   custom-op format (five files, evaluator contract, scoring, snapshots).

Related documents: [Hardware backends](hardware_backends.md) (interface and
checklist), [Hardware plugin guide](hardware_plugin.md) (plugin README and
JSON -> `.py` generator), [Custom operators](custom_ops.md) (upstream task
format).

---

## 1. Hardware layer adaptation

### 1.1 Interface: `AccelBackend`

Defined in `src/hiker/gpu_runner/accel/base.py`. One class per vendor:

| Group | Fields / methods | Purpose |
|---|---|---|
| Identity / detection | `name`, `vendor`, `cli`, `visible_devices_env`, `extra_visible_env_vars`, `verified`, `is_default` | `name` is the `HIKER_ACCEL` id; `cli` is the management CLI used for auto-detection and queries; `visible_devices_env` pins one card; `is_default` is True only for NVIDIA (fallback when detection finds nothing) |
| Query / describe | `query() -> [CardInfo]`, `describe() -> CardModel / None`, `brief(model)`, `occupied_mb` | `CardInfo(index, mem_free_mb, mem_used_mb, mem_total_mb, util_pct, n_procs, occupied_mb)`; `describe` supplies the hardware line of the task brief; `brief` optionally adds architecture hints |
| Containers | `docker_device_args(index)`, `container_env(index)`, `host_env(index)` | Docker flags exposing exactly one card; visible-device env inside the container / for the `direct` backend (override when the runtime does not renumber cards, e.g. Ascend passes the host chip number) |
| Images / profiling | `agent_image`, `eval_image`, `profilers` | Default agent (workspace + dev) image, eval (judger) image, profiler executable names |
| Agent container | `agent_runtime`, `agent_dns`, `requires_bench_env`, `supports_cap_add` | `--runtime` (e.g. `runc` on Ascend), default `--dns` (e.g. `223.5.5.5`), whether the image needs SOL-ExecBench / `FLASHINFER_TRACE_DIR`, whether dev containers may get `--cap-add SYS_ADMIN` |
| Extensions | `skills`, `skill_sources`, `extra_env` | Repo `skills/<name>` directories owned by this vendor; extra host skill directories (each with `SKILL.md`); extra env var names allowed into exec containers |

Keep parsers as static/class methods so recorded CLI output can be unit-tested.
A failing CLI must return `[]` / `None`, never raise. Call vendor CLIs through
`run_cli(cmd)` (which goes through the monkeypatchable `accel._run`).

### 1.2 Two ways to install a backend

**Option A: external plugin (recommended, no repository edits)**

Fill a JSON copy of `src/hiker/gpu_runner/accel/backends/_template.json` and
generate the plugin:

```bash
hiker accel check ~/mycard.json
hiker accel gen   ~/mycard.json -o ~/.config/hiker/accel.d/mycard.py
```

Place the `.py` in any of these directories (later directories override earlier
ones for the same backend `name`):

1. `/etc/hiker/accel.d/`
2. `~/.config/hiker/accel.d/`
3. directories listed in `HIKER_ACCEL_PLUGIN_DIR` (`:`-separated)

**Where the class is registered**: no repository file is edited. When a process
imports `hiker.gpu_runner.accel`, `load_plugins()` at the bottom of
`src/hiker/gpu_runner/accel/__init__.py` scans the plugin directories, executes
every `*.py` not starting with `_`, finds every `AccelBackend` subclass defined in
that module with a non-empty `name`, and calls `register_backend(cls, override=True)`,
updating:

- `accel.BACKEND_CLASSES` (ordered tuple, also auto-detection order)
- `accel.BACKENDS` (`name -> class` dict)

`detect()`, `default_image()`, `profilers()`, and `visible_env()` all read these
registries. A plugin may also call `register_backend(MyBackend)` explicitly.

**Option B: in-repo backend**

Put the class under `src/hiker/gpu_runner/accel/backends/<vendor>.py` and add it to
the `BACKEND_CLASSES` tuple in `backends/__init__.py`. Built-in and external
backends share the same contract.

### 1.3 JSON template fields (`_template.json`)

- Identity: `class_name`, `name`, `vendor`, `cli`, `visible_devices_env`,
  `extra_visible_env_vars`, `verified`, `is_default`
- Images / profiling / occupancy: `agent_image`, `eval_image`, `profilers`, `occupied_mb`
- Agent container: `agent_runtime`, `agent_dns`, `requires_bench_env`,
  `supports_cap_add`, `skills`, `skill_sources`, `extra_env`
- Methods:
  - `query`: `{"cmd": ["{cli}", "info"], "parser": "csv5|gmi_table|rocm_csv"}`
    (or `query_python` for a full method body)
  - `describe`: `{"cmd": [], "parser": ""}` (empty derives from `query()`, or use
    `describe_python`)
  - `docker_device_args`: token list with `{index}` substitution (or
    `docker_device_args_python`)
  - Optional `container_env` / `host_env` (values may contain `{index}`),
    `brief_note` / `brief_python`
  - Escape hatches: `extra_python`, `query_python`, `describe_python`,
    `docker_device_args_python`, `container_env_python`, `host_env_python`,
    `brief_python`
- Placeholders: `{cli}` and `{index}`

Generator: `src/hiker/gpu_runner/accel/plugin_gen.py` (behind `hiker accel check` /
`hiker accel gen`). `check` reports missing fields, invalid parsers, syntax errors
and warnings; `gen` compiles the generated module before writing it.

### 1.4 Steps to add a vendor

1. Prepare agent and eval images (the JSON only names their tags; they must exist
   on the host's Docker daemon).
2. Fill `_template.json`, run `hiker accel check`, then `hiker accel gen -o
   <accel.d>/<name>.py`.
3. Vendor skill docs: either place them under repo `skills/` and list `skills`,
   or point `skill_sources` at host directories containing `SKILL.md`.
4. Verify on hardware:
   - `HIKER_ACCEL=<name> hiker gpus`: every card parsed correctly, idle cards not
     marked occupied
   - `hiker gpu-run` (dev and eval) sees exactly one card (`device_count() == 1`)
   - Agent workspace container starts; `hiker` works inside; only this vendor's
     skills plus `hiker-framework` are mounted; `HIKER_ACCEL` and
     `HIKER_ACCEL_PLUGIN_DIR` are present; `accel.detect()` resolves the plugin
   - `hiker-gpud` serves a request end-to-end over its socket
5. Flip `verified` to `true` in the JSON and regenerate.

---

## 2. Agent and judger containers

### 2.1 Container images (where they live, how the framework picks them)

The framework does not store image files; it stores **image tags** and passes
them to the host's Docker on `docker run`.

| Image | Used by | Ascend example |
|---|---|---|
| agent image (`agent_image`) | agent workspace container (`container.py`); `hiker gpu-run` `purpose=dev` container | `solx-agent-ascend:cann921-claude2.1.326` |
| eval / judger image (`eval_image`) | seed evaluation, `hiker selftest`, submit pre-check, official evaluation, `hiker eval` `purpose=eval` container | `solx-eval-ascend:vllm034-cann930` |

Where images live: the **host Docker daemon's local image store** (visible with
`docker images`) on the machine running `hiker-gpud` / launcher / broker. They are
not files in the repo or run directory. The framework never builds or pulls images;
`docker run` fails if the tag is missing locally.

How to tell the framework which image to use (highest priority first):

1. **Backend plugin fields** `agent_image` / `eval_image` in the JSON/backend class
   (recommended; `hiker accel gen` writes them into the plugin).
2. **Runtime env overrides**: `HIKER_AGENT_IMAGE` / `HIKER_EVAL_IMAGE` (set for
   launcher, `hiker-gpud`, broker).
3. **Built-in backend defaults** in `accel/backends/nvidia.py` and
   `accel/backends/ascend.py`.

Selection:

```python
agent_image() = HIKER_AGENT_IMAGE or accel.default_image("agent")
eval_image()  = HIKER_EVAL_IMAGE  or accel.default_image("eval")
image(purpose) = agent_image() if purpose == "dev" else eval_image()
```

- The agent workspace container always uses `agent_image()`.
- Exec containers use `image(purpose)`; `runner.classify()` upgrades a command that
  invokes the official evaluator from dev to eval (profiler-wrapped commands stay
  dev).

Where images come from:

- **NVIDIA**: `infra/Dockerfile` + `infra/build.sh`; `bash infra/build.sh` builds
  `hiker-agent:<version>` and `hiker-eval:<version>` from `sol-execbench:latest`.
- **Ascend**: no Dockerfile in this repo; use the externally built
  `solx-agent-ascend:*` / `solx-eval-ascend:*` images. Rebuild/tag externally and
  update the JSON or env vars.
- **New vendor**: build/load/pull two images on the host and put their tags in the
  JSON. Use pinned tags, not `latest`.

Image contract:

- `ENTRYPOINT` must execute the passed command (`exec "$@"`): the agent workspace
  runs `sleep infinity`, dev containers run `bash -c <DEV_WRAPPER> ...`, eval
  containers run `python3 <problem>/eval.py ...`.
- Agent image: `bash`, `python3`, node and agent CLIs (claude/codex/agy). It does
  not need a baked-in `hiker` command: `hiker` runs from the mounted `<lab>/src`,
  and `_SETUP` creates a shim if the image lacks one. No accelerator devices are
  mounted into the workspace container.
- Eval image: `python3` plus the task's evaluation dependencies (SOL-ExecBench
  stack, or `torch_npu` / `vllm_ascend` / `fla_npu` for Ascend operator tasks).
  Eval containers run with `--network none`, so they must not download packages at
  runtime. The default user and directory permissions must allow writing outputs.

Check the images are usable with:

```bash
docker images | grep -E "solx-|hiker-"
docker run --rm <image> python3 -c "import torch; print(torch.__version__)"
```

### 2.2 Agent container (agent workspace, no accelerator device)

Created by `src/hiker/infra/container.py` (`ContainerManager` / `build_run_argv`),
one per run, during the run's lifetime. The agent (claude/codex/agy) works inside.
It has **no GPU/NPU devices and no Docker socket**; commands needing a card go
through the mounted `hiker-gpud` unix socket.

| Setting | Source / behavior |
|---|---|
| Image | `agent_image()` |
| Runtime / DNS | `--runtime <backend.agent_runtime>` (`runc` on Ascend); `--dns <HIKER_AGENT_DNS or backend.agent_dns>` (`223.5.5.5` on Ascend) |
| Base flags | `--ipc=host --ulimit memlock=-1 --ulimit stack=67108864` |
| Env | `HIKER_ROOT=<lab>`, `PYTHONPATH=<lab>/src`, `HIKER_GPU_SOCKET=/var/run/hiker/gpu.sock`; non-default backend: `HIKER_ACCEL=<name>`; with plugin dirs: `HIKER_ACCEL_PLUGIN_DIR=<dirs>`; when `needs_bench = bench_repo.is_dir() or backend.requires_bench_env`: `FLASHINFER_TRACE_DIR` and `HIKER_BENCH_REPO`; optional proxy vars |
| Mounts (ro) | `<lab>:<lab>`; with `needs_bench`: `bench_repo:bench_repo` and `bench_repo:/sol-execbench`; plugin directories not inside `<lab>`; repo skills and `skill_sources`; ops tree masked with an empty dir (protects `baseline.py`) |
| Mounts (rw) | `<run_dir>:<run_dir>`; `<run>/.agent-home/{claude,codex,agy}` mapped to the CLI home dirs; `<sock_dir>:/var/run/hiker` |
| Masks / overlays | empty dir masking `<lab>/runs` (hides other runs); read-only overlays over `ledger/`, `state.json`, and `task/{ledger,queue,task}`; optional shared-memory masking |
| Skills | repo `skills/*` filtered by backend `skills` (other vendors' skills hidden, `hiker-framework` and unknown skills kept), mounted under each CLI's skill directory; `skill_sources` host dirs mounted the same way |
| Startup | `_SETUP` via `docker exec`: creates CLI dirs and the `hiker` shim; `infra/claude-settings.json` is copied to `<run>/.agent-home/claude/settings.json` |

Channels out of the container: writable `submit/` (git repository), `outbox/`
(submission/selftest requests), `state/` (handoff notes), and the gpud socket for
`hiker gpu-run` / `hiker selftest`.

### 2.3 Judger / exec container (`hiker gpu-run`, seed, selftest, submit, official eval)

Built by `src/hiker/gpu_runner/runner.py::build_docker_cmd`; one short-lived
container per `gpu_run` lease, destroyed when done (graceful stop then kill on
timeout).

| Setting | Source / behavior |
|---|---|
| Image | `purpose`: `eval` -> backend `eval_image`; `dev` -> backend `agent_image`; env overrides apply; `runner.classify()` upgrades evaluator commands to eval |
| Device exposure | `backend.docker_device_args(gpu)`: Ascend uses `--runtime ascend --device /dev/davinci<N>` plus existing `/dev/davinci_manager`, `/dev/devmm_svm`, `/dev/hisi_hdc` and `--group-add <davinci gid>` |
| Visible devices | all backends' `visible_env_vars()` are cleared, then `backend.container_env(gpu)` is set: Ascend sets `ASCEND_VISIBLE_DEVICES=<host chip number>` (no renumbering, so the host number is passed); `direct` mode uses `host_env` |
| Env | request `env` filtered by `env_allow()` (base `ENV_ALLOW` + backend `extra_env`); framework adds `SOLEXECBENCH_CACHE_PATH=/root/.cache/sol_execbench`, `TORCHINDUCTOR_COMPILE_THREADS=1`, `HIKER_ACCEL=<name>` for non-default backends, and `HIKER_ACCEL_PLUGIN_DIR` when plugin dirs exist |
| Mounts | `-w <cwd>`; `<task_scope(cwd)>` rw; `extra_mounts` (`out_dir`, `task_dir`, `problem_dir.parent`); `fixed_roots()` ro (bench tree, plugin dirs); read-only overlays; bench mount and `FLASHINFER_TRACE_DIR` when `bench.exists()` |
| Eval privileges | `--ipc=host --network none`, image default user, no extra capabilities; `--ulimit memlock=-1 --ulimit stack=67108864` |
| Dev privileges | `--user 0:0`, `--shm-size 16g`, `--network none`, `--entrypoint /bin/bash` + `DEV_WRAPPER` (signal forwarding and chown back to host uid); `--cap-add SYS_ADMIN` only if `backend.supports_cap_add` and `HIKER_DEV_CAP_ADD != 0` (Ascend disables it: the hosted dockerd rejects capability settings) |
| Scheduling | requests from the agent container go through `hiker-gpud` (container path `/var/run/hiker/gpu.sock` = host `sock_dir`); daemon `--gpus` limits agent GPU choice; launcher/broker host-side seed/official eval use `gpu_run` directly with `run.yaml` `gpu.gpus`; flock leases live in `HIKER_GPU_LEASE_DIR` (default `/tmp/hiker-gpu-leases`) |
| Evaluation command | `SolExecBenchEvaluator` runs in the eval container: for custom ops `python3 <problem>/eval.py <problem> --solution <solution.json> --config <config.json> --timeout <s> -o <traces.jsonl>`; outputs `traces.jsonl`, `eval.log`, `detail.csv` under `out_dir` |
| Snapshot | `broker.checkout_snapshot(task_dir, commit)` exports `submit/` via `git archive` into `evals/.snap-<commit12>/submit` and copies `task/manifest.json`; evaluation uses the snapshot `submit/` and the manifest's read-only problem directory |

Agents only touch files in the workspace; evaluation is requested through
`hiker selftest` / `hiker submit` -> outbox -> host launcher/broker.

### 2.4 Backend field to container mapping

| Backend field | Agent container | Judger / exec container |
|---|---|---|
| `agent_image` | image | `purpose=dev` image |
| `eval_image` | — | `purpose=eval` image |
| `agent_runtime` / `agent_dns` | `--runtime` / `--dns` | — |
| `docker_device_args(i)` | — | device flags |
| `visible_devices_env` / `container_env` / `host_env` | — | clears stale vars, sets visible devices |
| `requires_bench_env` | adds `FLASHINFER_TRACE_DIR` / `HIKER_BENCH_REPO` / bench mounts | combined with `bench.exists()` for `/sol-execbench` |
| `supports_cap_add` | — | selects `--cap-add SYS_ADMIN` for dev |
| `skills` / `skill_sources` | mounts skills | — |
| `extra_env` | — | added to `env_allow()` |
| plugin directories | mount + `HIKER_ACCEL_PLUGIN_DIR` + `HIKER_ACCEL` | same |

---

## 3. Task standard (custom operators / other tasks)

The framework's task-layer entry point is `task/manifest.json` (`DESIGN.md §5.1`).
Tasks should use the existing **custom-op format** (`docs/custom_ops.md`): no
adapter and no core edits are needed.

```
<HIKER_OPS_ROOT>/<Category>/<name>/      # default <repo>/ops/<Category>/<name>/
├── definition.json      # required: interface / axes / inputs / outputs / custom_inputs_entrypoint
├── reference.py         # required: run(...) correctness baseline + get_inputs(...); seed kernel derives from it
├── workload.jsonl       # required: one workload per line (uuid / axes / inputs / tolerance)
├── baseline.py          # optional: hidden baseline implementation; else reference is the baseline
├── timings.csv          # optional: recorded baseline_ms / sol_ms (by 1-based line or uuid)
└── eval.py              # optional: custom evaluator (same CLI contract as sol-execbench)
```

### 3.1 File requirements

- `definition.json` (validated by SOL-ExecBench pydantic `Definition`): `name`,
  `axes` (var/const/expr), `inputs` (each key must match `reference.run()`'s
  parameter name and order; `shape` is a list of axis names or `null`; `dtype` such
  as `bfloat16`), `outputs`, optional `custom_inputs_entrypoint`, `description`,
  `reference` (overwritten by `reference.py` at staging).
- `reference.py`: must define top-level `run(...)`; if
  `definition.custom_inputs_entrypoint` is set (e.g. `get_inputs`), that function
  must exist. `kernel_seed.derive_kernel()` strips `get_inputs` via AST to produce
  the `submit/kernel.py` seed (hence the seed is a 1.0x baseline).
- `workload.jsonl`: each line has unique `uuid`, `axes` (`dict[str, non-negative
  int]`), `inputs` (per input: `custom`, `random`, `scalar`, or `safetensors`;
  `custom` cannot be mixed with non-custom), and `tolerance` (allowed keys:
  `max_atol`, `max_rtol`, `required_matched_ratio`, `max_error_cap`,
  `allow_negative_inf`).
- `timings.csv`: `workload,baseline_ms,sol_ms` (`workload` is a 1-based line
  number or uuid). If every workload has `sol_ms`, metric is `sol_score`; otherwise
  `speedup`. Recorded `baseline_ms` is used as the frozen baseline; otherwise
  `prepare_baseline()` runs `reference.py`/`baseline.py` once before agents start
  and freezes `task/baseline_measured.csv`.
- `eval.py`: evaluator CLI contract:
  ```
  python3 eval.py <problem_dir> --solution <solution.json> --config <config.json> \
      --timeout <seconds> -o <traces.jsonl>
  ```
  - `<problem_dir>` is the staged read-only problem directory (the five visible
    files; in quick mode `workload.jsonl` contains only the selected subset);
  - `<solution.json>` points at the candidate `kernel.py::run` (`spec.entry_point`),
    loaded relative to `solution.json`;
  - `<config.json>` carries timing settings (`warmup_runs`, `iterations`, `seed`,
    `benchmark_reference`; may be ignored);
  - write one JSON line per workload to `traces.jsonl`:
    ```json
    {"workload": {"uuid": "...", "axes": {...}},
     "evaluation": {"status": "PASSED",
                    "performance": {"latency_ms": 0.123, "reference_latency_ms": 0.456},
                    "environment": {"hardware": "..."}}}
    ```
    Only `status == "PASSED"` and `latency_ms > 0` pass; any other status counts as
    failure (0 score).
- **Limitation**: `custom_op.stage()` copies only the five visible files into
  `task/problem/`; subdirectories/extra data files are not staged. Data needed by
  the evaluator must be embedded in those files (or generated inside `eval.py`).
- **Gate-only workloads**: workloads that only check correctness and must not
  affect the score can stay out of `workload.jsonl` and be checked inside `eval.py`;
  on failure, mark all emitted traces `FAILED`.

### 3.2 Scoring and commands

- `metric = speedup`: per workload `score = baseline_ms / latency_ms` (failure = 0);
  `score_mean` is the arithmetic mean over evaluated workloads. See
  `docs/benchmarks.md` for `sol_score`.
- Quick mode selects the first 25% (`quick_head25`); full mode evaluates every line
  of `workload.jsonl`.
- Common commands:
  ```bash
  hiker op check <op_dir>
  hiker op add <op_dir> --category MyCategory --name my_op
  hiker init runs/<run-id>
  hiker eval --task-dir <task_dir>
  hiker selftest --quick --task-dir <task_dir>
  ```
- Submission flow: the agent submits from the container -> outbox -> broker
  evaluates a snapshot with the evaluator -> `detail.csv` / ledger / gate.

### 3.3 Worked example

An Ascend 910C vendor plugin JSON example lives at
`src/hiker/gpu_runner/accel/backends/_example_ascend.json`, and a standard
custom-op task can be selected with
`select: {operators: [<Category>/<name>]}` using the stock
`SolExecBenchProvider` / `SolExecBenchEvaluator`.
