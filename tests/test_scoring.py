from __future__ import annotations

from hiker.bench.adapters.sol_execbench import scoring
from hiker.bench.adapters.sol_execbench.workloads import RefRow


def _trace(axes, status="PASSED", lat=10.0, ref_lat=10.0, spd=None):
    perf = {"latency_ms": lat, "reference_latency_ms": ref_lat}
    if spd is not None:
        perf["speedup_factor"] = spd
    return {"workload": {"axes": axes},
            "evaluation": {"status": status, "performance": perf,
                           "environment": {"hardware": "Test GPU"}}}


def test_score_tie_baseline_is_half():
    refs = [RefRow(0, {"n": 4}, baseline_ms=10.0, sol_ms=2.0)]
    res = scoring.score(refs, refs, [_trace({"n": 4}, lat=10.0)])
    assert res.status == "ok"
    assert res.n_passed == 1 and res.n_total == 1
    assert abs(res.score_mean - 0.5) < 1e-6


def test_score_at_sol_is_one():
    refs = [RefRow(0, {"n": 4}, baseline_ms=10.0, sol_ms=2.0)]
    res = scoring.score(refs, refs, [_trace({"n": 4}, lat=2.0)])
    assert abs(res.score_mean - 1.0) < 1e-6
    assert res.speedup_vs_sol_geomean == 1.0


def test_score_failed_workload_zero():
    refs = [RefRow(0, {"n": 4}, baseline_ms=10.0, sol_ms=2.0)]
    res = scoring.score(refs, refs, [_trace({"n": 4}, status="FAILED")])
    assert res.status == "partial_fail"
    assert res.n_passed == 0
    assert res.score_mean == 0.0
    assert res.latency_geomean_ms is None


def test_score_partial_fail_mixed():
    refs = [RefRow(0, {"n": 4}, 10.0, 2.0), RefRow(1, {"n": 8}, 20.0, 4.0)]
    traces = [_trace({"n": 4}, lat=10.0), _trace({"n": 8}, status="FAILED")]
    res = scoring.score(refs, refs, traces)
    assert res.status == "partial_fail"
    assert res.n_passed == 1 and res.n_total == 2
    assert abs(res.score_mean - 0.25) < 1e-6  # (0.5 + 0.0)/2


def test_score_error_when_rc_nonzero_no_traces():
    refs = [RefRow(0, {"n": 4}, 10.0, 2.0)]
    res = scoring.score(refs, refs, [], eval_rc=1)
    assert res.status == "error"
    assert res.n_total == 1 and res.n_passed == 0


def test_score_ab_keeps_prerecorded_baseline():
    """abab only replaces the candidate timing (bb mean), **not the scoring baseline** --
    the baseline is always the pre-recorded value.

    This used to replace the baseline with the live a_mean, so "on par with the live
    reference" was always 0.5 (the seed is derived from the reference, so the seed was
    always 0.50).
    """
    refs = [RefRow(0, {"n": 4}, baseline_ms=10.0, sol_ms=2.0)]
    ab = {0: {"b_mean": 5.0, "a_mean": 12.0, "b1": 5.0, "b2": 5.0,
              "a1": 12.0, "a2": 12.0, "spread_pct": 0.0, "retests": 0}}
    res = scoring.score(refs, refs, [_trace({"n": 4}, lat=4.0)], ab=ab)
    # timing is the bb mean 5.0, baseline is still the pre-recorded 10.0
    # -> (10-2)/((5-2)+(10-2)) = 8/11
    assert abs(res.score_mean - (8.0 / 11.0)) < 1e-6
    row = res.rows[0]
    assert row["baseline_source"] == "csv"
    assert float(row["baseline_latency_ms"]) == 10.0
    # the live A is still recorded (reference_latency_ms, speedup_vs_reference), diagnostic only
    assert float(row["reference_latency_ms"]) == 12.0
    assert abs(float(row["speedup_vs_reference"]) - 12.0 / 5.0) < 1e-6
    assert row["ab_a1_ms"] and row["ab_b1_ms"]


def test_score_ab_reference_equal_candidate_is_not_half():
    """When candidate == live reference (as for the seed), the score must be determined by the
    pre-recorded baseline, not 0.5."""
    refs = [RefRow(0, {"n": 4}, baseline_ms=0.12, sol_ms=0.03)]
    ab = {0: {"b_mean": 1.5, "a_mean": 1.5, "b1": 1.5, "b2": 1.5,
              "a1": 1.5, "a2": 1.5, "spread_pct": 0.0, "retests": 0}}
    res = scoring.score(refs, refs, [_trace({"n": 4}, lat=1.5)], ab=ab)
    assert abs(res.score_mean - (0.09 / (1.47 + 0.09))) < 1e-6
    assert res.score_mean < 0.1


def test_score_writes_detail_csv(tmp_path):
    refs = [RefRow(0, {"n": 4}, 10.0, 2.0)]
    out = tmp_path / "detail.csv"
    res = scoring.score(refs, refs, [_trace({"n": 4}, lat=4.0)], detail_csv=out)
    assert out.exists()
    from hiker import util
    rows = util.read_csv(out)
    assert rows[0]["status"] == "PASSED"
    assert res.detail_csv == str(out)
    assert res.eval_meta["hardware"] == "Test GPU"


def test_score_aligns_ambiguous_axes_by_uuid():
    # L1/016 shape: all axes empty; the two workloads differ only by workload.uuid in the trace
    refs = [RefRow(0, {}, baseline_ms=10.0, sol_ms=2.0),
            RefRow(1, {}, baseline_ms=20.0, sol_ms=2.0)]
    t0, t1 = _trace({}, lat=10.0), _trace({}, lat=2.0)
    t0["workload"]["uuid"], t1["workload"]["uuid"] = "a", "b"
    res = scoring.score(refs, refs, [t1, t0], by_uuid={"a": refs[0], "b": refs[1]})
    # #0 is on par with baseline = 0.5, #1 hits SOL exactly = 1.0
    assert abs(res.score_mean - 0.75) < 1e-6
