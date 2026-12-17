"""run.yaml -> execution plan (DESIGN §4.2).

All configuration lives in a single run.yaml; **agent config sits inside the flow section,
not at the top level** (decision 9).
"""

from __future__ import annotations

import dataclasses
import os
import pathlib
import re
from typing import Any, Dict, List, Optional, Set

import yaml

from .. import util
from ..bench.adapters.sol_execbench import SolExecBenchProvider
from ..gpu_runner import policy as gpolicy

_DUR = re.compile(r"^\s*(\d+(?:\.\d+)?)\s*([smhd]?)\s*$")
_MULT = {"": 1, "s": 1, "m": 60, "h": 3600, "d": 86400}


_SWITCH = {"on": True, "true": True, "yes": True, "1": True,
           "off": False, "false": False, "no": False, "0": False}


def parse_switch(v: Any, *, key: str, default: bool = False) -> bool:
    """on / off switch. YAML 1.1 reads bare on/off/yes/no as bool, quoted ones as strings --
    both are accepted; any other value fails before the run starts instead of silently
    falling back to the default."""
    if v is None:
        return default
    if isinstance(v, bool):
        return v
    s = str(v).strip().lower()
    if s not in _SWITCH:
        raise ValueError(f"run.yaml {key} only accepts on / off (or true / false), got {v!r}")
    return _SWITCH[s]


def parse_duration(v: Any, default: float = 7200.0) -> float:
    if v is None:
        return default
    if isinstance(v, (int, float)):
        return float(v)
    m = _DUR.match(str(v))
    if not m:
        raise ValueError(f"cannot parse duration {v!r} (e.g. 7200 / 2h / 45m)")
    return float(m.group(1)) * _MULT[m.group(2)]


@dataclasses.dataclass
class TaskPlan:
    task_id: str
    budget_seconds: float
    dir_name: str


@dataclasses.dataclass
class RunPlan:
    run_dir: pathlib.Path
    cfg: Dict[str, Any]
    tasks: List[TaskPlan]

    @property
    def flow_cfg(self) -> Dict[str, Any]:
        return self.cfg.get("flow") or {}

    @property
    def flow_name(self) -> str:
        name = self.flow_cfg.get("name")
        if not name:
            raise ValueError("run.yaml is missing flow.name")
        return name

    @property
    def parallel_tasks(self) -> int:
        return int((self.cfg.get("parallel") or {}).get("tasks", 1))

    @property
    def parallel_evals(self) -> int:
        return int((self.cfg.get("parallel") or {}).get("evals", 1))

    @property
    def gate_cfg(self) -> Dict[str, Any]:
        return self.cfg.get("gate") or {}

    @property
    def gpu_policy(self) -> str:
        return (self.cfg.get("gpu") or {}).get("policy", "LEAST_OCCUPIED")

    @property
    def gpu_gpus(self) -> Optional[Set[int]]:
        """GPU allow-list for seed / broker official evaluation (`gpu.gpus: [2,3,4,5]`);
        unset = all GPUs.

        Agent-side selftest / gpu-run go through hiker-gpud, whose range is gpud's `--gpus`,
        unrelated to this setting.
        """
        return gpolicy.parse_gpus((self.cfg.get("gpu") or {}).get("gpus"))

    @property
    def memory_sharing(self) -> bool:
        """`memory_sharing: on|off` (default off): whether claude in the agent container shares
        the repo-root submodule `shared-memory/` as its auto-memory (mounts and settings in
        infra/container.py). codex is unaffected."""
        return parse_switch(self.cfg.get("memory_sharing"), key="memory_sharing")

    @property
    def submit_policy(self) -> Dict[str, Any]:
        s = dict(self.cfg.get("submit") or {})
        s.setdefault("max_submissions", 50)
        s.setdefault("min_interval_seconds", 120)
        return s

    @property
    def eval_ab(self) -> Dict[str, Any]:
        """run.yaml eval section -> live A/B/A/B comparison parameters (see evaluator.AB_DEFAULTS).

        eval:
          abab: true          # enable A/B/A/B for official evaluation (seed/broker)
          bb: false           # true = run the **candidate** twice back to back, no live reference
          jitter_tol: 0.15    # two A's or two B's differ by more than this -> jitter, retest
          max_retest: 2

        `bb` is for tasks whose torch reference is extremely slow (FIB gqa / mla: one
        reference pass takes over ten minutes). Jitter detection still works (reduced to
        comparing the two candidate runs) and scoring is unchanged (it only ever uses the
        pre-recorded baseline); the cost is losing the reference_latency_ms /
        speedup_vs_reference diagnostic columns.
        """
        e = dict(self.cfg.get("eval") or {})
        return {
            "enabled": bool(e.get("abab", False)),
            "bb": bool(e.get("bb", False)),
            "jitter_tol": float(e.get("jitter_tol", 0.15)),
            "max_retest": int(e.get("max_retest", 2)),
        }

    @property
    def eval_per_workload_timeout(self) -> int:
        """run.yaml `eval.per_workload_timeout` -> sol-execbench `--timeout` (seconds).

        The name follows the evaluator parameter, but it is really the limit for the **whole
        eval_driver subprocess** (all workloads combined, including reference timing);
        default 600 = official CLI default. Raise it for tasks with a very slow torch
        reference: on Quant/031 a single reference call takes up to 3.1s and a full pass
        861s, so 600 always times out and the task always scores 0/16.
        An abab pair is two back-to-back passes, so `eval_timeout` must be > 2 x this value.
        """
        e = dict(self.cfg.get("eval") or {})
        return int(e.get("per_workload_timeout", 600))


def dir_name_for(task_id: str) -> str:
    return task_id.replace("/", "__")


def load_secrets(run_dir: pathlib.Path) -> List[str]:
    """Load `runs/<run-id>/secrets.env` into os.environ and return the loaded key names.

    Secrets **never go into run.yaml**: run.yaml gets archived with the experiment, pasted
    into reports and committed to git; once a secret is in there it cannot be taken back.
    run.yaml only says `api_key_env: <variable name>`; the real value lives in the
    gitignored secrets.env next to it.

    Existing environment variables are **not overridden** -- to swap a key temporarily,
    `KEY=xxx hiker run ...` takes effect directly.
    """
    f = pathlib.Path(run_dir) / "secrets.env"
    if not f.exists():
        return []
    loaded = []
    for raw in f.read_text().splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, _, v = line.partition("=")
        k = k.strip().removeprefix("export ").strip()
        v = v.strip().strip("'\"")
        if k and k not in os.environ:
            os.environ[k] = v
        if k:
            loaded.append(k)
    return loaded


def normalize_flow_dir(cfg: Dict[str, Any], run_dir: pathlib.Path) -> None:
    """Resolve `flow.dir` to an absolute path in place, **anchoring relative paths at the run
    directory** (not the cwd).

    `flow.dir` is the "this run ships its own copy of the flow" switch:
    `launcher.load_flow()` uses it to locate both `flow.py` (exec_module) and `prompts/`
    (`TaskHandle.render`), so copying `flows/<name>/` wholesale into `runs/<id>/flow/` and
    pointing at it gives a single experiment run-specific prompt edits without polluting
    the in-repo flow or affecting other concurrent runs.

    Why normalization is required here: previously `flow.dir` was the raw YAML string and
    was first wrapped in `pathlib.Path()` only in `launcher.py` -- the repo never calls
    `os.chdir`, so a relative path was interpreted against **the launcher process's cwd**.
    `dir: flow` (relative to the run dir, the most natural way to write it) was never
    found; `dir: runs/<id>/flow` only worked when `hiker run` was typed from the repo root,
    and `cd runs && hiker run <id>` failed with
    `FileNotFoundError: flow '<name>' ... flow.py` -- which looks like a broken flow but is
    only a different path base.

    Anchored at `run_dir` rather than the repo root: the use case of this field is "the run
    directory ships its own flow", so anchoring at the repo root would be a detour. With
    this, `dir: flow` in run.yaml is enough, and **the whole run directory is
    self-contained and can be moved as a unit**; archiving and reproduction only need that
    one directory. Absolute paths are kept as-is (still `resolve()`d to strip `..` and
    symlinks), and `~` is expanded as usual.
    """
    flow = cfg.get("flow")
    if not isinstance(flow, dict):
        return
    raw = flow.get("dir")
    if not raw:
        return
    p = pathlib.Path(str(raw)).expanduser()
    flow["dir"] = str(p.resolve() if p.is_absolute() else (run_dir / p).resolve())


def load(run_yaml: pathlib.Path) -> RunPlan:
    # Always resolve to absolute paths: these paths end up on the command line of
    # short-lived exec containers, where a relative path would not resolve to the same place.
    run_yaml = pathlib.Path(run_yaml).resolve()
    if run_yaml.is_dir():
        run_yaml = run_yaml / "run.yaml"
    cfg = yaml.safe_load(run_yaml.read_text()) or {}
    run_dir = run_yaml.parent
    load_secrets(run_dir)
    normalize_flow_dir(cfg, run_dir)
    gpolicy.parse_gpus((cfg.get("gpu") or {}).get("gpus"))  # bad gpu.gpus fails before the run
    # A mistyped value or a mangled key name (`memory sharing:`, `memory-sharing:`) would
    # silently fall back to off and quietly change the experimental condition -- always
    # fail before the run starts
    for k in cfg:
        if (str(k).strip().lower().replace("-", "_").replace(" ", "_") == "memory_sharing"
                and k != "memory_sharing"):
            raise ValueError(f"run.yaml key {k!r} should be written as memory_sharing")
    parse_switch(cfg.get("memory_sharing"), key="memory_sharing")

    provider = SolExecBenchProvider()
    select = cfg.get("select") or {}
    default_budget = parse_duration(select.get("budget"), 7200.0)

    budgets: Dict[str, float] = {}
    for cat, c in (select.get("categories") or {}).items():
        for tid in provider.list_tasks({"categories": {cat: c or {}}}):
            budgets[tid] = parse_duration((c or {}).get("budget"), default_budget)
    for op in select.get("operators") or []:
        if isinstance(op, dict):
            budgets[op["name"]] = parse_duration(op.get("budget"), default_budget)
        else:
            budgets[op] = default_budget

    ordered = provider.list_tasks(select)
    tasks = [TaskPlan(t, budgets.get(t, default_budget), dir_name_for(t)) for t in ordered]
    if not tasks:
        raise ValueError("run.yaml select did not match any task")
    return RunPlan(run_dir=run_dir, cfg=cfg, tasks=tasks)


def write_plan(plan: RunPlan) -> None:
    util.write_csv(
        plan.run_dir / "plan.tsv",
        ["task_id", "budget_seconds", "dir_name"],
        [dataclasses.asdict(t) for t in plan.tasks],
    )
