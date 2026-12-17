"""Workload table: strict alignment between the CSV (baseline/sol) and workload.jsonl.

Note the axes on the two sides have **different granularity**:
  * axes in workload.jsonl / traces contain only **var** axes, e.g. {"batch_size":16,"seq_len":512}
  * workload_axes_json in sol_execbench_workloads.csv contains **all** axes (var+const+expr)
so alignment uses subset matching: trace.axes ⊆ csv.axes, and it **must hit exactly one row**.

DESIGN §7.3: 0 hits or >1 hits always **raise**, with no greedy fallback. A silent
misalignment would produce a score table that looks plausible but is entirely wrong, which
is far more dangerous than crashing.

**The only exception: tasks whose axes can't tell workloads apart** (e.g. L1/016, whose 16
workload.jsonl rows all have axes `{}` and differ only in inputs; FlashInfer-Bench/016 and 017
likewise). Then align by **row order**: accept the i-th row of the sorted CSV only if the
jsonl row count == the CSV row count, row i is in the axes hit set, and the result is a
one-to-one mapping. Rationale: on all 232 tasks with unambiguous axes, CSV workload_index
equals the jsonl row order row by row (measured), so row order is the official numbering
anyway. On the trace side, look up by the `uuid` each jsonl row carries (the eval tool copies
it verbatim into the trace's workload.uuid) instead of relying on axes.
All other cases (0 hits, row counts don't match, the positional row is not in the hit set)
still raise.
"""

from __future__ import annotations

import dataclasses
import json
import pathlib
from typing import Dict, List, Optional

from .... import util


class AlignmentError(RuntimeError):
    pass


@dataclasses.dataclass(frozen=True)
class RefRow:
    workload_index: int
    axes: Dict[str, object]
    baseline_ms: float
    #: None = no speed-of-light time for this workload (custom ops without ``sol_ms``);
    #: scoring then reports speedup over baseline only.
    sol_ms: Optional[float]
    #: Where ``baseline_ms`` came from, written to detail.csv's ``baseline_source``:
    #: ``csv`` (SOL-ExecBench's pre-recorded table), or for custom ops ``recorded`` /
    #: ``baseline.py`` / ``reference``.
    baseline_source: str = "csv"


def load_ref_rows(kernel_name: str, csv_path: Optional[pathlib.Path] = None) -> List[RefRow]:
    rows = util.read_csv(csv_path or util.workloads_csv())
    out = [
        RefRow(
            workload_index=int(r["workload_index"]),
            axes=json.loads(r["workload_axes_json"]),
            baseline_ms=float(r["baseline_latency_ms"]),
            sol_ms=float(r["sol_ms"]),
        )
        for r in rows
        if r.get("kernel_name") == kernel_name
    ]
    if not out:
        raise AlignmentError(f"kernel {kernel_name!r} not found in the workloads table")
    out.sort(key=lambda r: r.workload_index)
    return out


def match(ref_rows: List[RefRow], axes: Dict[str, object], *, what: str = "workload") -> RefRow:
    """The unique row with axes ⊆ row.axes; raise otherwise."""
    hits = [r for r in ref_rows if all(r.axes.get(k) == v for k, v in axes.items())]
    if len(hits) == 1:
        return hits[0]
    raise AlignmentError(
        f"{what} alignment failed: axes={json.dumps(axes, sort_keys=True)} "
        f"matched {len(hits)} rows "
        f"(expected exactly 1). Refusing to guess; check that the workloads table and the task "
        f"are the same version."
    )


def load_workload_file(problem_dir: pathlib.Path) -> List[Dict[str, object]]:
    path = pathlib.Path(problem_dir) / "workload.jsonl"
    with open(path) as f:
        return [json.loads(line) for line in f if line.strip()]


def resolve_lines(ref_rows: List[RefRow], workloads: List[Dict[str, object]],
                  lines: Optional[List[int]] = None) -> List[RefRow]:
    """Row i of workload.jsonl (i in lines, default all) -> CSV row. A unique axes hit takes
    precedence; when axes are ambiguous, fall back to row order (conditions in the module
    docstring); if any condition fails, raise AlignmentError."""
    ref_rows = sorted(ref_rows, key=lambda r: r.workload_index)
    out: List[RefRow] = []
    for i in (range(len(workloads)) if lines is None else lines):
        axes = workloads[i].get("axes") or {}
        what = f"workload.jsonl:{i}"
        hits = [r for r in ref_rows if all(r.axes.get(k) == v for k, v in axes.items())]
        if len(hits) > 1 and len(workloads) == len(ref_rows) and ref_rows[i] in hits:
            out.append(ref_rows[i])
        else:
            out.append(match(ref_rows, axes, what=what))
    if len({r.workload_index for r in out}) != len(out):
        raise AlignmentError(
            "workload.jsonl alignment failed: multiple rows map to the same CSV workload_index; "
            "refusing to guess."
        )
    return out


def uuid_map(workloads: List[Dict[str, object]], lines: List[int],
             rows: List[RefRow]) -> Dict[str, RefRow]:
    """uuid of each evaluated row -> its CSV row (rows and lines correspond one-to-one; rows
    without a uuid are left out)."""
    return {str(workloads[i]["uuid"]): r
            for i, r in zip(lines, rows) if workloads[i].get("uuid")}


def match_trace(ref_rows: List[RefRow], trace: Dict[str, object],
                by_uuid: Optional[Dict[str, RefRow]] = None) -> RefRow:
    """trace -> CSV row: look up workload.uuid first; if not found, fall back to a unique
    axes hit."""
    wl = trace.get("workload") or {}
    u = wl.get("uuid") if isinstance(wl, dict) else None
    if by_uuid and u and str(u) in by_uuid:
        return by_uuid[str(u)]
    return match(ref_rows, (wl.get("axes") if isinstance(wl, dict) else None) or {},
                 what="trace")


def index_workload_lines(problem_dir: pathlib.Path, ref_rows: List[RefRow]) -> List[int]:
    """Row i of workload.jsonl -> its workload_index in the CSV."""
    return [r.workload_index
            for r in resolve_lines(ref_rows, load_workload_file(problem_dir))]
