# Writing an accelerator plugin

A new hardware vendor can be installed **without touching the EvoKernel source tree**: one
Python file dropped into a plugin directory. The framework loads it at startup, and
`hiker`, `hiker-gpud`, the exec runner and the agent workspace container all use it like the
built-in NVIDIA / Ascend backends.

## Where to put the file

Scanned in this order (later directories override earlier ones for the same backend `name`):

1. `/etc/hiker/accel.d/`
2. `~/.config/hiker/accel.d/`
3. every directory in `HIKER_ACCEL_PLUGIN_DIR` (`:`-separated)

Only `*.py` files not starting with `_` are loaded. A file that fails to import prints a
warning and is skipped; it never takes down the host process.

The plugin directories are mounted read-only into the agent workspace container and the
exec containers, and `HIKER_ACCEL_PLUGIN_DIR` is passed to them, so inside-container `hiker`
commands see the same backends.

## Fill-in JSON -> generated plugin

Instead of writing the Python by hand, fill in the JSON template and generate the file:

```bash
cp src/hiker/gpu_runner/accel/backends/_template.json ~/mycard.json
# edit ~/mycard.json (empty strings/lists are the blanks)
hiker accel check ~/mycard.json
hiker accel gen ~/mycard.json -o ~/.config/hiker/accel.d/mycard.py
```

`hiker accel check` prints missing/empty required fields and warnings (no profilers,
missing `skill_sources` dirs); `hiker accel gen` refuses an incomplete spec and writes a
ready-to-load plugin file. The generator maps the JSON fields onto the same `AccelBackend`
contract; three parts have presets with a Python escape hatch:

| JSON | Meaning |
|---|---|
| `class_name`, `name`, `vendor`, `cli`, `visible_devices_env`, `extra_visible_env_vars`, `verified`, `is_default`, `agent_image`, `eval_image`, `profilers`, `occupied_mb`, `agent_runtime`, `agent_dns`, `requires_bench_env`, `supports_cap_add`, `skills`, `skill_sources`, `extra_env` | same fields as the table below |
| `query.cmd` + `query.parser` | command tokens (`{cli}` substituted) + one of the presets `csv5` / `gmi_table` / `rocm_csv` (see `accel/parsers.py`) |
| `query_python` | optional: body of `query(self)` (replaces the preset) |
| `describe.cmd` + `describe.parser` | optional; empty means derive from `query()` |
| `describe_python` | optional: body of `describe(self)` |
| `docker_device_args` | token list, `{index}` substituted per card |
| `docker_device_args_python` | optional: body of `docker_device_args(self, index)` |
| `container_env` / `host_env` | optional maps; values may contain `{index}` |
| `container_env_python` / `host_env_python` / `brief_python` | optional method bodies |
| `brief_note` | optional note for the task brief |
| `extra_python` | optional free Python block inserted before the class (helpers/imports) |

`sol_execbench` / task descriptions can then carry architecture notes through `brief_note`
or `brief_python`.

## Minimal plugin (hand-written equivalent)

```python
# ~/.config/hiker/accel.d/mycard.py
from hiker.gpu_runner.accel import (
    AccelBackend, CardInfo, CardModel, register_backend, run_cli,
)


class MyCardBackend(AccelBackend):
    name = "mycard"                  # HIKER_ACCEL=mycard
    vendor = "MyCard"
    cli = "mycard-smi"
    visible_devices_env = "MYCARD_VISIBLE_DEVICES"

    agent_image = "mycard-agent:v1"
    eval_image = "mycard-eval:v1"
    profilers = ("mycard-prof",)
    occupied_mb = 1024

    # Optional: host skill dirs (each holds SKILL.md), mounted into the agent container
    skill_sources = ("/opt/mycard/skills/mycard-profiling-skill",)

    @staticmethod
    def parse_smi(text: str):
        cards = []
        for line in text.splitlines():
            parts = [p.strip() for p in line.split(",")]
            if len(parts) == 5:
                i, free, used, total, util = (int(x) for x in parts)
                cards.append(CardInfo(i, free, used, total, util))
        return sorted(cards, key=lambda c: c.index)

    def query(self):
        return self.parse_smi(run_cli([self.cli, "--query"]))

    def describe(self):
        cards = self.query()
        if not cards:
            return None
        return CardModel(name=self.vendor, arch=self.name, mem_gb=cards[0].mem_total_mb // 1024,
                         count=len(cards))

    def docker_device_args(self, index):
        return ["--runtime", "mycard", "--device", f"/dev/mycard{index}"]


register_backend(MyCardBackend)   # optional: classes defined in the file are auto-registered
```

Then `HIKER_ACCEL=mycard hiker gpus` or plain auto-detection (first backend whose CLI is on
`PATH` and reports a card; `cli` must be set).

## The registration list (what to fill in)

The same list is what `_template.json` / `hiker accel check` validate.

| Group | Field / method | Notes |
|---|---|---|
| identity | `name` | unique id for `HIKER_ACCEL` and logs |
| | `vendor`, `cli` | human name; management CLI on `PATH` (used by auto-detection) |
| | `visible_devices_env`, `extra_visible_env_vars` | env var that pins one card + aliases to clear |
| | `verified`, `is_default` | set `verified=True` only after real-hardware checks; leave `is_default=False` |
| query | `query()` → `[CardInfo]` | index, free/used/total MiB, util %, n_procs (and `occupied_mb` threshold) |
| | `describe()` → `CardModel` or `None` | name, arch, mem_gb, count — used in the task brief |
| | `brief(model)` | optional `(arch heading, note)` override for the task brief |
| containers | `docker_device_args(index)` | flags exposing exactly one card |
| | `container_env(index)` / `host_env(index)` | override if the runtime does not renumber or needs aliases |
| images | `agent_image`, `eval_image` | pinned tags that exist on the machine (env overrides still apply) |
| profiling | `profilers` | profiler executable names (a profiler-wrapped eval stays dev) |
| agent container | `agent_runtime` | `--runtime` for the agent workspace container ("" = daemon default) |
| | `agent_dns` | default `--dns` ("" = none; `HIKER_AGENT_DNS` overrides) |
| | `requires_bench_env` | `False` if the images do not require SOL-ExecBench / `FLASHINFER_TRACE_DIR` |
| | `supports_cap_add` | `False` if the docker daemon rejects `--cap-add SYS_ADMIN` |
| | `skills` | repo `skills/<name>` directories belonging to this vendor |
| | `skill_sources` | extra host directories (each with `SKILL.md`), mounted as skills |
| | `extra_env` | env var names allowed through into exec containers |
| tests | → | parser / docker flags / container argv; see `tests/test_accel.py`, `tests/test_accel_adaptation.py` |

Use `run_cli(cmd)` (which calls the currently registered `accel._run`) for vendor CLI calls,
and make parsers static/class methods so they can be tested on recorded output. A failing CLI
must return `[]` / `None`, never raise; `run_cli` already returns `""` on errors.

## What the plugin does not provide

- **Container images**: build or pull `agent_image` / `eval_image` separately and write their
  names in the plugin. `HIKER_AGENT_IMAGE` / `HIKER_EVAL_IMAGE` can override at runtime.
- **Skill docs**: put them under repo `skills/` (declare names in `skills`) or anywhere on the
  host (declare full paths in `skill_sources`).

## Verification on real hardware

1. `HIKER_ACCEL=<name> hiker gpus` — every card parsed with sane free/used/util/procs,
   idle cards not marked occupied.
2. `hiker gpu-run ... python3 -c '...device_count...'` with `purpose=dev` and default `eval`
   — one card visible (`device_count() == 1`), expected image selected.
3. Agent workspace container (`ContainerManager.create()`): starts with the declared runtime /
   DNS; `hiker` command works inside; only this vendor's skills (plus `hiker-framework`) are
   mounted; `HIKER_ACCEL` and `HIKER_ACCEL_PLUGIN_DIR` are present.
4. `hiker-gpud` on a separate socket/lease dir can serve a request end-to-end.
5. Set `verified = True` in the plugin and re-run the checks.
