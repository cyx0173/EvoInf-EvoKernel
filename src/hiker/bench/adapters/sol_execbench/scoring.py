"""Scoring (DESIGN §7.3).

sol_score(w) = (baseline - sol) / ((lat - sol) + (baseline - sol))
    lat == sol      -> 1.0   reaches speed-of-light
    lat == baseline -> 0.5   on par with baseline
    lat -> inf      -> 0.0
    failed/missing  -> 0.0

**For SOL-ExecBench tasks the baseline is always the benchmark's pre-recorded value**
(data/sol_execbench_workloads.csv), the only yardstick consistent with the official numbers;
the reference measured live by abab is used only for jitter detection and diagnostics, never
for scoring (rationale in _detail_row). Custom ops bring their own baseline (recorded, or
measured once per task and frozen; see custom_op.py) and may lack a SOL time, in which case
the metric is the speedup over baseline instead of sol_score.

speedup_vs_sol = sol_ms / lat   <= 1.0, 1.0 = reaches SOL (decision 1)

Aggregation follows the original score.py of the predecessor project:
    score_mean          = arithmetic mean of sol_score over all evaluated workloads (failures = 0);
                          with metric "speedup": mean of speedup_vs_baseline (failures = 0)
    latency_geomean_ms  = geometric mean of latency over the passing workloads
"""

from __future__ import annotations

import json
import pathlib
from typing import Any, Dict, List, Optional

from .... import util
from ...contract import DETAIL_HEADER, EvalResult
from .workloads import RefRow, match_trace

#: ``EvalResult.metric`` values: what ``score_mean`` averages.
METRIC_SOL = "sol_score"    # SOL-ExecBench score: 0.5 = on par with baseline, 1.0 = SOL
METRIC_SPEEDUP = "speedup"  # speedup over baseline: 1.0 = on par with baseline


def _detail_row(
    ref: RefRow, trace: Optional[Dict[str, Any]], ab: Optional[Dict[str, Any]] = None
) -> Dict[str, Any]:
    status, lat, ref_lat, spd_ref = "MISSING", None, None, None
    if trace is not None:
        ev = trace.get("evaluation") or {}
        status = ev.get("status") or "UNKNOWN"
        perf = ev.get("performance") or {}
        lat = perf.get("latency_ms")
        ref_lat = perf.get("reference_latency_ms")
        spd_ref = perf.get("speedup_factor")
    passed = status == "PASSED" and lat is not None and lat > 0

    # A/B/A/B (eval.abab): AB counts as valid only if both passes passed; the candidate
    # timing is the bb mean and the live reference is the aa mean. **The live A is only
    # for jitter detection and diagnostics, never for scoring** -- the scoring baseline is
    # always the benchmark's pre-recorded value (baseline_ms in
    # data/sol_execbench_workloads.csv), the only yardstick consistent with the official numbers.
    #
    # Using the live reference as the baseline would give any matching kernel a score
    # of 0.5 regardless of the benchmark timing. Retest the pair to handle jitter.
    baseline_ms = ref.baseline_ms
    extra: Dict[str, Any] = {}
    if ab is not None:
        extra = {
            "ab_b1_ms": util.fmt(ab.get("b1")), "ab_b2_ms": util.fmt(ab.get("b2")),
            "ab_a1_ms": util.fmt(ab.get("a1")), "ab_a2_ms": util.fmt(ab.get("a2")),
            "ab_spread_pct": util.fmt(ab.get("spread_pct"), 2),
            "ab_retests": ab.get("retests", 0),
        }
        if passed and ab.get("b_mean"):
            lat = ab["b_mean"]
            if ab.get("a_mean"):
                ref_lat = ab["a_mean"]   # live reference: only feeds speedup_vs_reference
    score: Optional[float] = None
    if passed:
        spd_base = baseline_ms / lat
        if ref.sol_ms is not None:
            denom = (lat - ref.sol_ms) + (baseline_ms - ref.sol_ms)
            score = (baseline_ms - ref.sol_ms) / denom if denom > 0 else 1.0
            spd_sol = ref.sol_ms / lat
        else:
            spd_sol = None      # no SOL time (custom op): report speedup over baseline only
        if (spd_ref is None or ab is not None) and ref_lat:
            spd_ref = ref_lat / lat
    else:
        lat, spd_base, spd_sol = None, None, None
        score = 0.0 if ref.sol_ms is not None else None
    return {
        "workload_index": ref.workload_index,
        "axes_json": json.dumps(ref.axes, sort_keys=True, separators=(",", ":")),
        "status": status,
        "latency_ms": util.fmt(lat),
        "reference_latency_ms": util.fmt(ref_lat),
        "baseline_latency_ms": util.fmt(baseline_ms),
        "sol_ms": util.fmt(ref.sol_ms),
        "speedup_vs_reference": util.fmt(spd_ref, 4),
        "speedup_vs_baseline": util.fmt(spd_base, 4),
        "speedup_vs_sol": util.fmt(spd_sol, 4),
        "sol_score": "" if score is None else f"{score:.4f}",
        "baseline_source": ref.baseline_source if passed else "",
        **extra,
        "_lat": lat,
        "_score": score,
        "_spd_base": spd_base,
        "_spd_sol": spd_sol,
    }


def score(
    ref_rows: List[RefRow],
    expected: List[RefRow],
    traces: List[Dict[str, Any]],
    *,
    mode: str = "full",
    detail_csv: Optional[pathlib.Path] = None,
    eval_meta: Optional[Dict[str, Any]] = None,
    eval_rc: int = 0,
    ab: Optional[Dict[int, Dict[str, Any]]] = None,
    by_uuid: Optional[Dict[str, RefRow]] = None,
) -> EvalResult:
    """expected = workloads that should be evaluated this time (full set or subset);
    traces = the traces actually obtained.
    ab = per-workload_index paired timings in A/B/A/B mode (see evaluator._ab_evaluate).
    by_uuid = jsonl uuid -> CSV row (workloads.uuid_map); tasks whose axes can't tell
    workloads apart are aligned through it."""
    by_index: Dict[int, Dict[str, Any]] = {}
    for t in traces:
        hit = match_trace(ref_rows, t, by_uuid)  # strict alignment; ambiguity raises
        by_index[hit.workload_index] = t

    rows = [
        _detail_row(r, by_index.get(r.workload_index),
                    (ab or {}).get(r.workload_index))
        for r in expected
    ]
    n_total = len(rows)
    passed = [r for r in rows if r["_lat"] is not None]
    # Metric: sol_score when every evaluated workload has a SOL time (always true for
    # SOL-ExecBench tasks); otherwise speedup over baseline (custom ops without sol_ms).
    # Either way a failed workload contributes 0, so "pass everything first" still dominates.
    metric = METRIC_SOL if all(r.sol_ms is not None for r in expected) else METRIC_SPEEDUP
    if metric == METRIC_SOL:
        per_wl = [r["_score"] or 0.0 for r in rows]
    else:
        per_wl = [r["_spd_base"] or 0.0 for r in rows]
    score_mean = (sum(per_wl) / n_total) if n_total else 0.0
    lat_geo = util.geomean([r["_lat"] for r in passed])
    sol_geo = (util.geomean([r["_spd_sol"] for r in passed])
               if metric == METRIC_SOL else None)
    base_geo = util.geomean([r["_spd_base"] for r in passed])

    hardware = ""
    for t in traces:
        hardware = ((t.get("evaluation") or {}).get("environment") or {}).get("hardware") or ""
        if hardware:
            break

    if detail_csv:
        util.write_csv(detail_csv, DETAIL_HEADER, rows)

    if eval_rc != 0 and not traces:
        status = "error"
    elif n_total and len(passed) == n_total:
        status = "ok"
    else:
        status = "partial_fail"

    meta = dict(eval_meta or {})
    meta.setdefault("hardware", hardware)
    return EvalResult(
        status=status,
        mode=mode,
        n_passed=len(passed),
        n_total=n_total,
        score_mean=score_mean,
        latency_geomean_ms=lat_geo,
        speedup_vs_sol_geomean=sol_geo,
        speedup_vs_baseline_geomean=base_geo,
        metric=metric,
        detail_csv=str(detail_csv) if detail_csv else None,
        rows=[{k: v for k, v in r.items() if not k.startswith("_")} for r in rows],
        eval_meta=meta,
    )
