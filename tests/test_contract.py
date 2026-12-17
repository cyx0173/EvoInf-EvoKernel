from __future__ import annotations

import pytest

from hiker.bench import contract


def test_detail_header_has_ab_columns():
    for col in ("workload_index", "sol_score", "baseline_source",
                "ab_b1_ms", "ab_a1_ms", "ab_spread_pct", "ab_retests"):
        assert col in contract.DETAIL_HEADER


def test_eval_result_to_json():
    r = contract.EvalResult(
        status="ok", mode="full", n_passed=3, n_total=3, score_mean=0.7,
        latency_geomean_ms=1.2, speedup_vs_sol_geomean=0.9,
        detail_csv="d.csv", rows=[{"a": 1}], eval_meta={"hardware": "Test GPU"})
    j = r.to_json()
    assert j["schema_version"] == contract.SCHEMA_VERSION
    assert j["status"] == "ok" and j["n_passed"] == 3
    assert j["eval_meta"]["hardware"] == "Test GPU"
    assert "rows" not in j  # to_json does not export detail rows
    assert j["error"] is None


def test_abstract_classes_cannot_instantiate():
    with pytest.raises(TypeError):
        contract.TaskProvider()
    with pytest.raises(TypeError):
        contract.Evaluator()
