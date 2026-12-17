"""User-defined operator tasks ("custom ops").

A custom op is a directory in the SOL-ExecBench problem format plus a few optional
files, so the stock ``sol-execbench`` evaluator can grade it unchanged:

    ops/<Category>/<name>/
    ├─ definition.json   required  interface: axes / inputs / outputs (SOL-ExecBench schema).
    │                              Its ``reference`` field may be omitted -- it is filled in
    │                              from reference.py when the task is materialized.
    ├─ reference.py      required  torch reference: ``run(...)`` is ground truth for the
    │                              correctness check; ``get_inputs(axes, device)`` (or the
    │                              function named by ``custom_inputs_entrypoint``) builds inputs.
    ├─ workload.jsonl    required  test cases: one JSON object per line (uuid / axes /
    │                              inputs / tolerance).
    ├─ baseline.py       optional  a (usually faster) implementation with the same ``run``
    │                              signature; its measured latency is the speedup anchor.
    ├─ timings.csv       optional  pre-recorded per-workload times:
    │                              ``workload,baseline_ms,sol_ms`` (``workload`` = 1-based line
    │                              number in workload.jsonl, or the workload uuid; either time
    │                              column may be empty or absent).
    └─ eval.py           optional  custom evaluation script with the same command-line and
                                   output contract as ``sol-execbench`` (see docs/custom_ops.md).
                                   Absent -> the stock ``sol-execbench`` evaluator is used.

Baseline per workload, first match wins:
    recorded ``baseline_ms`` > measured ``baseline.py`` > measured torch reference.
Measured baselines are timed once per task (host side, before the agents start) and
frozen in ``task/baseline_measured.csv``, so every evaluation of the task uses the same
anchor -- the same reason SOL-ExecBench ships pre-recorded baselines.

Metric: ``sol_score`` when every workload has ``sol_ms``; otherwise ``speedup`` (each
workload's speedup over its baseline, failures count as 0).

``baseline.py`` is deliberately **not** copied into the agent-visible task directory:
it is the yardstick, not a hint. The host reads it from the op source directory.
"""

from __future__ import annotations

import csv
import dataclasses
import json
import pathlib
import re
from typing import Dict, List, Optional

from .... import util
from .workloads import AlignmentError, RefRow

REQUIRED_FILES = ("definition.json", "reference.py", "workload.jsonl")
OPTIONAL_FILES = ("baseline.py", "timings.csv", "eval.py")
#: Files copied into the agent-visible ``task/problem/`` directory.
VISIBLE_FILES = ("definition.json", "reference.py", "workload.jsonl", "timings.csv", "eval.py")

#: Category names owned by SOL-ExecBench; custom ops may not reuse them, so a task id
#: always resolves to exactly one problem directory.
RESERVED_CATEGORIES = ("L1", "L2", "Quant", "FlashInfer-Bench")

MEASURED_CSV = "baseline_measured.csv"
MEASURED_HEADER = ["workload_index", "baseline_ms", "source"]

METRIC_SOL = "sol_score"
METRIC_SPEEDUP = "speedup"

#: ``baseline_source`` values in detail.csv.
SRC_RECORDED = "recorded"
SRC_BASELINE = "baseline.py"
SRC_REFERENCE = "reference"

_NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]*$")

TOLERANCE_KEYS = {"max_atol", "max_rtol", "required_matched_ratio", "max_error_cap",
                  "allow_negative_inf"}


def ops_root() -> pathlib.Path:
    """Where custom ops live: ``$HIKER_OPS_ROOT`` or ``<repo>/ops``."""
    import os
    return pathlib.Path(os.environ.get("HIKER_OPS_ROOT") or util.repo_root() / "ops")


def find(task_id: str) -> Optional[pathlib.Path]:
    """Source directory of custom op ``<Category>/<name>``, or None if it is not one."""
    if "/" not in task_id:
        return None
    cat, name = task_id.split("/", 1)
    d = ops_root() / cat / name
    return d.resolve() if (d / "definition.json").is_file() else None


def categories() -> List[str]:
    root = ops_root()
    if not root.is_dir():
        return []
    return sorted(p.name for p in root.iterdir() if p.is_dir() and not p.name.startswith("."))


def list_ops(category: str) -> List[str]:
    d = ops_root() / category
    if not d.is_dir():
        return []
    return sorted(p.name for p in d.iterdir() if (p / "definition.json").is_file())


# --------------------------------------------------------------------------------------
# timings.csv / measured baseline
# --------------------------------------------------------------------------------------

@dataclasses.dataclass
class Timing:
    baseline_ms: Optional[float] = None
    sol_ms: Optional[float] = None


def _float(s: Optional[str]) -> Optional[float]:
    s = (s or "").strip()
    if not s:
        return None
    v = float(s)
    if v <= 0:
        raise ValueError(f"times must be > 0, got {s!r}")
    return v


def read_timings(problem_dir: pathlib.Path,
                 workloads: List[Dict[str, object]]) -> Dict[int, Timing]:
    """timings.csv -> {workload_index (1-based): Timing}. Missing file -> {}."""
    path = pathlib.Path(problem_dir) / "timings.csv"
    if not path.is_file():
        return {}
    by_uuid = {str(w.get("uuid")): i + 1 for i, w in enumerate(workloads)}
    out: Dict[int, Timing] = {}
    with open(path, newline="") as f:
        rows = list(csv.DictReader(f))
    for n, r in enumerate(rows, start=2):
        key = (r.get("workload") or "").strip()
        if key.isdigit():
            idx = int(key)
        elif key in by_uuid:
            idx = by_uuid[key]
        else:
            raise ValueError(f"timings.csv:{n}: workload {key!r} is neither a 1-based line "
                             f"number nor a uuid from workload.jsonl")
        if not 1 <= idx <= len(workloads):
            raise ValueError(f"timings.csv:{n}: workload {idx} out of range 1..{len(workloads)}")
        if idx in out:
            raise ValueError(f"timings.csv:{n}: workload {idx} listed twice")
        try:
            out[idx] = Timing(_float(r.get("baseline_ms")), _float(r.get("sol_ms")))
        except ValueError as e:
            raise ValueError(f"timings.csv:{n}: {e}") from None
    return out


def read_measured(task_dir: pathlib.Path) -> Dict[int, tuple]:
    """task/baseline_measured.csv -> {workload_index: (baseline_ms, source)}."""
    path = pathlib.Path(task_dir) / "task" / MEASURED_CSV
    if not path.is_file():
        return {}
    return {int(r["workload_index"]): (float(r["baseline_ms"]), r["source"])
            for r in util.read_csv(path)}


def write_measured(task_dir: pathlib.Path, measured: Dict[int, tuple]) -> None:
    """Freeze ``{workload_index: (baseline_ms, source)}`` in task/baseline_measured.csv."""
    rows = [{"workload_index": i, "baseline_ms": util.fmt(ms), "source": src}
            for i, (ms, src) in sorted(measured.items())]
    util.write_csv(pathlib.Path(task_dir) / "task" / MEASURED_CSV, MEASURED_HEADER, rows)


def missing_baselines(problem_dir: pathlib.Path, task_dir: pathlib.Path) -> List[int]:
    """Workload indices that have neither a recorded nor a measured baseline yet."""
    wl = load_workloads(problem_dir)
    rec = read_timings(problem_dir, wl)
    meas = read_measured(task_dir)
    return [i for i in range(1, len(wl) + 1)
            if (rec.get(i) or Timing()).baseline_ms is None and i not in meas]


# --------------------------------------------------------------------------------------
# rows for scoring
# --------------------------------------------------------------------------------------

def load_workloads(problem_dir: pathlib.Path) -> List[Dict[str, object]]:
    with open(pathlib.Path(problem_dir) / "workload.jsonl") as f:
        return [json.loads(line) for line in f if line.strip()]


def metric(problem_dir: pathlib.Path) -> str:
    wl = load_workloads(problem_dir)
    rec = read_timings(problem_dir, wl)
    full_sol = bool(wl) and all((rec.get(i) or Timing()).sol_ms for i in range(1, len(wl) + 1))
    return METRIC_SOL if full_sol else METRIC_SPEEDUP


def ref_rows(problem_dir: pathlib.Path, task_dir: pathlib.Path,
             measured: Optional[Dict[int, tuple]] = None) -> List[RefRow]:
    """Scoring rows for a custom op: one per workload.jsonl line, workload_index = line
    number (1-based), the line's own axes, and the resolved baseline / sol times.

    Raises AlignmentError if a baseline is still missing -- the caller should have run
    the baseline measurement first (``SolExecBenchEvaluator.prepare_baseline``).
    ``measured`` overrides the frozen file (used when task/ is read-only).
    """
    wl = load_workloads(problem_dir)
    rec = read_timings(problem_dir, wl)
    meas = measured if measured is not None else read_measured(task_dir)
    rows = []
    for i, w in enumerate(wl, start=1):
        t = rec.get(i) or Timing()
        if t.baseline_ms is not None:
            base, src = t.baseline_ms, SRC_RECORDED
        elif i in meas:
            base, src = meas[i]
        else:
            raise AlignmentError(
                f"custom op: workload {i} has no baseline yet (no timings.csv baseline_ms and "
                f"no task/{MEASURED_CSV}); run the baseline measurement on the host first "
                f"(`hiker run` does it before the agents start; `hiker eval` does it on demand)")
        rows.append(RefRow(workload_index=i, axes=dict(w.get("axes") or {}),
                           baseline_ms=base, sol_ms=t.sol_ms, baseline_source=src))
    return rows


# --------------------------------------------------------------------------------------
# validation (used by `hiker op check` / `hiker op add` and at materialize time)
# --------------------------------------------------------------------------------------

def _upstream_models():
    """SOL-ExecBench's pydantic models, or None when they cannot be imported on this host
    (they only need pydantic, not torch)."""
    import sys
    src = str(util.bench_repo() / "src")
    added = src not in sys.path
    if added:
        sys.path.insert(0, src)
    try:
        from sol_execbench.core.data import Definition, Workload
        return Definition, Workload
    except Exception:
        return None
    finally:
        if added:
            sys.path.remove(src)


def _top_level_functions(py: pathlib.Path) -> List[str]:
    import ast
    tree = ast.parse(py.read_text(), filename=str(py))
    return [n.name for n in tree.body if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))]


def check(op_dir: pathlib.Path, *, name: Optional[str] = None) -> List[str]:
    """Validate a custom op directory. Returns warnings; raises ValueError on errors."""
    op_dir = pathlib.Path(op_dir)
    errors: List[str] = []
    warnings: List[str] = []
    for f in REQUIRED_FILES:
        if not (op_dir / f).is_file():
            errors.append(f"missing required file {f}")
    if errors:
        raise ValueError(f"{op_dir}: " + "; ".join(errors))
    if name is not None and not _NAME_RE.match(name):
        errors.append(f"op name {name!r}: use letters, digits, '.', '_', '-' "
                      "(first character a letter or digit)")

    try:
        definition = json.loads((op_dir / "definition.json").read_text())
    except json.JSONDecodeError as e:
        raise ValueError(f"definition.json is not valid JSON: {e}") from None
    try:
        workloads = load_workloads(op_dir)
    except json.JSONDecodeError as e:
        raise ValueError(f"workload.jsonl is not valid JSON lines: {e}") from None
    if not workloads:
        errors.append("workload.jsonl has no workloads")

    # reference.py: must parse and define run() (+ the custom input generator if declared)
    try:
        funcs = _top_level_functions(op_dir / "reference.py")
    except SyntaxError as e:
        raise ValueError(f"reference.py does not parse: {e}") from None
    if "run" not in funcs:
        errors.append("reference.py must define a top-level run(...)")
    entry = definition.get("custom_inputs_entrypoint")
    if entry and entry not in funcs:
        errors.append(f"reference.py must define {entry}(...) "
                      "(definition.json custom_inputs_entrypoint)")
    ref_src = (op_dir / "reference.py").read_text()
    if definition.get("reference") and definition["reference"] != ref_src:
        warnings.append("definition.json 'reference' differs from reference.py; "
                        "reference.py wins")

    if (op_dir / "baseline.py").is_file():
        try:
            if "run" not in _top_level_functions(op_dir / "baseline.py"):
                errors.append("baseline.py must define a top-level run(...)")
        except SyntaxError as e:
            errors.append(f"baseline.py does not parse: {e}")

    # workloads: unique uuids, tolerance keys spelled right (pydantic would silently
    # ignore a typo such as `required_match_ratio` and grade with the default)
    uuids = [str(w.get("uuid") or "") for w in workloads]
    if any(not u for u in uuids):
        errors.append("every workload needs a non-empty uuid")
    if len(set(uuids)) != len(uuids):
        errors.append("workload uuids must be unique")
    for i, w in enumerate(workloads, start=1):
        bad = set(w.get("tolerance") or {}) - TOLERANCE_KEYS
        if bad:
            errors.append(f"workload.jsonl:{i}: unknown tolerance keys {sorted(bad)} "
                          f"(allowed: {sorted(TOLERANCE_KEYS)})")

    models = _upstream_models()
    if models is None:
        warnings.append("SOL-ExecBench models not importable (bench_repo missing or no "
                        "pydantic); only structural checks were run")
    else:
        Definition, Workload = models
        d = dict(definition)
        d["reference"] = ref_src
        try:
            Definition(**d)
        except Exception as e:
            errors.append(f"definition.json does not match the SOL-ExecBench schema: {e}")
        for i, w in enumerate(workloads, start=1):
            try:
                Workload(**w)
            except Exception as e:
                errors.append(f"workload.jsonl:{i}: {e}")
                break

    try:
        rec = read_timings(op_dir, workloads)
    except ValueError as e:
        errors.append(str(e))
        rec = {}
    n = len(workloads)
    n_base = sum(1 for t in rec.values() if t.baseline_ms is not None)
    n_sol = sum(1 for t in rec.values() if t.sol_ms is not None)
    if 0 < n_sol < n:
        warnings.append(f"timings.csv has sol_ms for {n_sol}/{n} workloads; sol_score needs "
                        "all of them, so this op is scored by speedup over baseline")
    if n_base == n and (op_dir / "baseline.py").is_file():
        warnings.append("every workload has a recorded baseline_ms; baseline.py is unused")
    if errors:
        raise ValueError(f"{op_dir}:\n  - " + "\n  - ".join(errors))
    return warnings


def summary(op_dir: pathlib.Path) -> Dict[str, object]:
    """What the evaluator will do with this op (for `hiker op check`)."""
    op_dir = pathlib.Path(op_dir)
    wl = load_workloads(op_dir)
    rec = read_timings(op_dir, wl)
    n_base = sum(1 for t in rec.values() if t.baseline_ms is not None)
    if n_base == len(wl):
        base = "recorded (timings.csv)"
    elif (op_dir / "baseline.py").is_file():
        base = "baseline.py, measured once per task" + (
            f" ({n_base} workloads recorded)" if n_base else "")
    else:
        base = "torch reference, measured once per task" + (
            f" ({n_base} workloads recorded)" if n_base else "")
    return {
        "workloads": len(wl),
        "baseline": base,
        "metric": metric(op_dir),
        "evaluator": "eval.py (custom)" if (op_dir / "eval.py").is_file()
                     else "sol-execbench (stock)",
    }


# --------------------------------------------------------------------------------------
# staging into a task directory
# --------------------------------------------------------------------------------------

def stage(op_dir: pathlib.Path, dest: pathlib.Path) -> pathlib.Path:
    """Copy the agent-visible files into ``dest`` (= task/problem) and inline reference.py
    into definition.json, which is where ``sol-execbench`` reads the reference from."""
    import shutil
    op_dir, dest = pathlib.Path(op_dir), pathlib.Path(dest)
    if dest.exists():
        shutil.rmtree(dest)
    dest.mkdir(parents=True)
    for f in VISIBLE_FILES:
        if (op_dir / f).is_file():
            shutil.copyfile(op_dir / f, dest / f)
    definition = json.loads((op_dir / "definition.json").read_text())
    definition["reference"] = (op_dir / "reference.py").read_text()
    if definition.get("hf_id") == "":
        definition["hf_id"] = None      # "" fails the upstream schema
    (dest / "definition.json").write_text(json.dumps(definition, indent=4) + "\n")
    return dest


# --------------------------------------------------------------------------------------
# scaffold (`hiker op init`)
# --------------------------------------------------------------------------------------

SCAFFOLD_DEFINITION = {
    "name": "my_op",
    "description": "y = x * scale + bias, elementwise.",
    "axes": {
        "n": {"type": "var", "description": "Number of elements"},
    },
    "custom_inputs_entrypoint": "get_inputs",
    "inputs": {
        "x": {"shape": ["n"], "dtype": "float32"},
        "scale": {"shape": None, "dtype": "float32"},
        "bias": {"shape": None, "dtype": "float32"},
    },
    "outputs": {
        "y": {"shape": ["n"], "dtype": "float32"},
    },
}

SCAFFOLD_REFERENCE = '''import torch


def get_inputs(axes_and_scalars, device):
    """Build the inputs for one workload. Called with a fixed seed, once per correctness round."""
    n = axes_and_scalars["n"]
    return {
        "x": torch.randn(n, dtype=torch.float32, device=device),
        "scale": 2.0,
        "bias": 0.5,
    }


def run(x, scale, bias):
    """Ground truth for the correctness check. Argument order = definition.json inputs."""
    return x * scale + bias
'''

SCAFFOLD_WORKLOADS = [
    {"uuid": "my-op-n1m", "axes": {"n": 1 << 20},
     "inputs": {"x": {"type": "custom"}, "scale": {"type": "custom"},
                "bias": {"type": "custom"}},
     "tolerance": {"max_atol": 1e-5, "max_rtol": 1e-5}},
    {"uuid": "my-op-n64m", "axes": {"n": 1 << 26},
     "inputs": {"x": {"type": "custom"}, "scale": {"type": "custom"},
                "bias": {"type": "custom"}},
     "tolerance": {"max_atol": 1e-5, "max_rtol": 1e-5}},
]

SCAFFOLD_TIMINGS = "workload,baseline_ms,sol_ms\n1,,\n2,,\n"


def scaffold(dest: pathlib.Path, name: str) -> pathlib.Path:
    """Write a minimal, valid custom op to ``dest`` for the user to edit."""
    dest = pathlib.Path(dest)
    if dest.exists() and any(dest.iterdir()):
        raise FileExistsError(f"{dest} exists and is not empty")
    dest.mkdir(parents=True, exist_ok=True)
    d = json.loads(json.dumps(SCAFFOLD_DEFINITION))
    d["name"] = name
    (dest / "definition.json").write_text(json.dumps(d, indent=4) + "\n")
    (dest / "reference.py").write_text(SCAFFOLD_REFERENCE)
    with open(dest / "workload.jsonl", "w") as f:
        for w in SCAFFOLD_WORKLOADS:
            f.write(json.dumps(w) + "\n")
    (dest / "timings.csv").write_text(SCAFFOLD_TIMINGS)
    return dest


def baseline_kind(op_dir: pathlib.Path) -> str:
    """The dominant baseline source of an op, for the SPEC wording: ``recorded`` when every
    workload has a recorded baseline_ms, else ``baseline.py`` / ``reference``."""
    op_dir = pathlib.Path(op_dir)
    wl = load_workloads(op_dir)
    rec = read_timings(op_dir, wl)
    if wl and all((rec.get(i) or Timing()).baseline_ms is not None
                  for i in range(1, len(wl) + 1)):
        return SRC_RECORDED
    return SRC_BASELINE if (op_dir / "baseline.py").is_file() else SRC_REFERENCE


def baseline_fingerprint(op_dir: pathlib.Path) -> str:
    """Hash of everything a measured baseline depends on (workloads + implementation +
    evaluator). A change invalidates task/baseline_measured.csv."""
    import hashlib
    op_dir = pathlib.Path(op_dir)
    h = hashlib.sha256()
    for f in ("workload.jsonl", "baseline.py", "reference.py", "eval.py"):
        p = op_dir / f
        h.update(f.encode() + b"\0" + (p.read_bytes() if p.is_file() else b"") + b"\0")
    return h.hexdigest()[:16]
