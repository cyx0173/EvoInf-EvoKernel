from __future__ import annotations

import pytest

from hiker.bench.adapters.sol_execbench import evaluator as E
from hiker.bench.adapters.sol_execbench.workloads import RefRow


def _trace(idx_axes, *, status="PASSED", lat=1.0, ref=2.0):
    return {
        "workload": {"axes": idx_axes},
        "evaluation": {"status": status,
                       "performance": {"latency_ms": lat, "reference_latency_ms": ref}},
    }


def test_trace_ok():
    assert E._trace_ok(_trace({"n": 1})) is True
    assert E._trace_ok(None) is False
    assert E._trace_ok(_trace({"n": 1}, status="FAILED")) is False
    assert E._trace_ok(_trace({"n": 1}, lat=0.0)) is False
    assert E._trace_ok({"evaluation": {}}) is False


def test_lat_helpers():
    t = _trace({"n": 1}, lat=3.0, ref=5.0)
    assert E._lat(t) == 3.0
    assert E._ref_lat(t) == 5.0
    empty = {"evaluation": {"performance": {}}}
    assert E._lat(empty) == 0.0
    assert E._ref_lat(empty) == 0.0


def test_spread():
    assert E._spread(10, 10) == 0.0
    assert E._spread(10, 11) == pytest.approx(0.1)
    assert E._spread(0, 5) == 0.0  # lo<=0 → 0


def test_select_subset_full():
    assert E.select_subset(4, mode=E.MODE_FULL) == [0, 1, 2, 3]


def test_select_subset_head():
    assert E.select_subset(8, mode=E.MODE_QUICK_HEAD, fraction=0.25) == [0, 1]
    assert E.select_subset(1, mode=E.MODE_QUICK_HEAD) == [0]  # at least 1


def test_select_subset_random_deterministic():
    a = E.select_subset(10, mode=E.MODE_QUICK_RANDOM, fraction=0.3, seed=7)
    b = E.select_subset(10, mode=E.MODE_QUICK_RANDOM, fraction=0.3, seed=7)
    assert a == b == sorted(a)
    assert len(a) == 3


def test_index_traces_matches_by_axes():
    rows = [RefRow(0, {"n": 1, "k": 9}, 1.0, 0.5),
            RefRow(1, {"n": 2, "k": 9}, 1.0, 0.5)]
    traces = [_trace({"n": 2}), _trace({"n": 1})]
    got = E.SolExecBenchEvaluator._index_traces(rows, traces)
    assert set(got) == {0, 1}
    assert got[0]["workload"]["axes"] == {"n": 1}


def test_pair_entry_stable():
    t1 = _trace({"n": 1}, lat=1.0, ref=2.0)
    t2 = _trace({"n": 1}, lat=1.05, ref=2.05)
    e = E.SolExecBenchEvaluator._pair_entry(t1, t2, tol=0.15)
    assert e["ok"] is True
    assert e["jitter"] is False
    assert e["b_mean"] == pytest.approx(1.025)
    assert e["a_mean"] == pytest.approx(2.025)


def test_pair_entry_jitter():
    t1 = _trace({"n": 1}, lat=1.0, ref=2.0)
    t2 = _trace({"n": 1}, lat=2.0, ref=2.0)  # B differs by 100%
    e = E.SolExecBenchEvaluator._pair_entry(t1, t2, tol=0.15)
    assert e["jitter"] is True


def test_pair_entry_one_side_fails_is_jitter():
    t1 = _trace({"n": 1})
    t2 = _trace({"n": 1}, status="FAILED")
    e = E.SolExecBenchEvaluator._pair_entry(t1, t2, tol=0.15)
    assert e["ok"] is False
    assert e["jitter"] is True


def test_pair_entry_both_fail_not_jitter():
    t1 = _trace({"n": 1}, status="FAILED")
    t2 = _trace({"n": 1}, status="FAILED")
    e = E.SolExecBenchEvaluator._pair_entry(t1, t2, tol=0.15)
    assert e["ok"] is False
    assert e["jitter"] is False


# --------- evaluate() end to end (stubbed at the GPU boundary, fully hermetic) ---------

def _bench_task(tmp_path):
    import json as _json
    pdir = tmp_path / "prob"
    pdir.mkdir()
    (pdir / "definition.json").write_text(_json.dumps({"name": "op_def", "hf_id": "x"}))
    with open(pdir / "workload.jsonl", "w") as f:
        f.write(_json.dumps({"axes": {"n": 1}}) + "\n")
        f.write(_json.dumps({"axes": {"n": 2}}) + "\n")
    td = tmp_path / "tasks" / "t1"
    (td / "task").mkdir(parents=True)
    (td / "submit").mkdir()
    (td / "submit" / "solution.json").write_text("{}")
    (td / "task" / "manifest.json").write_text(_json.dumps(
        {"task_id": "L1/001_op", "bench": {"problem_dir": str(pdir)}}))
    return td, pdir


def test_evaluate_quick_hermetic(tmp_path, monkeypatch):
    import json as _json

    from hiker.gpu_runner.client import GpuRunResult

    td, _ = _bench_task(tmp_path)
    rows = [RefRow(0, {"n": 1}, baseline_ms=2.0, sol_ms=1.0),
            RefRow(1, {"n": 2}, baseline_ms=2.0, sol_ms=1.0)]
    monkeypatch.setattr(E, "load_ref_rows", lambda op: rows)

    def fake_gpu_run(cmd, **kw):
        # parse the -o target and write a PASSED trace where the candidate is faster (1.5ms)
        out = cmd[cmd.index("-o") + 1]
        with open(out, "w") as f:
            f.write(_json.dumps(_trace({"n": 1}, lat=1.5, ref=2.0)) + "\n")
        return GpuRunResult(rc=0, gpu=3, duration_s=1.2, gpu_snapshot={"3": {}})

    monkeypatch.setattr(E.gpu, "gpu_run", fake_gpu_run)

    ev = E.SolExecBenchEvaluator(repo=tmp_path)
    out_dir = td / "evals" / "q"
    res = ev.evaluate(td, mode=E.MODE_QUICK_HEAD, fraction=0.5, out_dir=out_dir)

    assert res.status == "ok"
    assert res.n_passed == 1 and res.n_total == 1
    assert 0.5 < res.score_mean <= 1.0  # faster than baseline -> above 0.5
    assert (out_dir / "detail.csv").exists()
    assert (out_dir / "result.json").exists()
    sub = _json.loads((out_dir / "subset.json").read_text())
    assert sub["workload_index"] == [0]


def test_evaluate_no_output_sets_error(tmp_path, monkeypatch):
    from hiker.gpu_runner.client import GpuRunResult

    td, _ = _bench_task(tmp_path)
    rows = [RefRow(0, {"n": 1}, 2.0, 1.0), RefRow(1, {"n": 2}, 2.0, 1.0)]
    monkeypatch.setattr(E, "load_ref_rows", lambda op: rows)
    monkeypatch.setattr(E.gpu, "gpu_run",
                        lambda cmd, **kw: GpuRunResult(rc=1, gpu=None, duration_s=0.1,
                                                       error="boom"))
    ev = E.SolExecBenchEvaluator(repo=tmp_path)
    res = ev.evaluate(td, mode=E.MODE_QUICK_HEAD, fraction=0.5,
                      out_dir=td / "evals" / "q2")
    assert res.error and "evaluator produced no output" in res.error


def test_evaluate_abab_hermetic(tmp_path, monkeypatch):
    import json as _json

    from hiker.gpu_runner.client import GpuRunResult

    td, _ = _bench_task(tmp_path)
    rows = [RefRow(0, {"n": 1}, 2.0, 1.0), RefRow(1, {"n": 2}, 2.0, 1.0)]
    monkeypatch.setattr(E, "load_ref_rows", lambda op: rows)

    def fake_pair(self, problem, task_dir, config, pwt, out_dir, tag, run_kw, script=None):
        t = _trace({"n": 1}, lat=1.5, ref=2.0)
        return GpuRunResult(rc=0, gpu=1, duration_s=1.0), [t], [t]

    monkeypatch.setattr(E.SolExecBenchEvaluator, "_run_pair", fake_pair)
    ev = E.SolExecBenchEvaluator(repo=tmp_path)
    out_dir = td / "evals" / "ab"
    res = ev.evaluate(td, mode=E.MODE_QUICK_HEAD, fraction=0.5, out_dir=out_dir,
                      ab={"enabled": True, "jitter_tol": 0.15, "max_retest": 2})
    assert res.status == "ok"
    assert res.n_passed == 1
    meta = _json.loads((out_dir / "result.json").read_text())["eval_meta"]
    assert meta["ab"]["enabled"] is True
    assert meta["ab"]["retest_rounds"] == 0


# ---- eval.bb: run only the candidate twice, no live reference (added for FIB's gqa/mla) ----

def test_pair_entry_without_reference_still_detects_jitter():
    """In bb mode traces have no reference_latency_ms -- the jitter check degrades to comparing
    only the two candidate passes."""
    stable = [_trace({"n": 1}, lat=1.0, ref=0.0), _trace({"n": 1}, lat=1.05, ref=0.0)]
    e = E.SolExecBenchEvaluator._pair_entry(*stable, tol=0.15)
    assert e["ok"] is True and e["jitter"] is False
    assert e["a_mean"] is None                      # no live A, so these columns stay empty
    assert e["b_mean"] == pytest.approx(1.025)

    shaky = [_trace({"n": 1}, lat=1.0, ref=0.0), _trace({"n": 1}, lat=2.0, ref=0.0)]
    assert E.SolExecBenchEvaluator._pair_entry(*shaky, tol=0.15)["jitter"] is True


def test_ab_defaults_has_bb_off():
    """bb is off by default -- behavior of existing run.yaml files is unchanged."""
    assert E.AB_DEFAULTS["bb"] is False
    assert E.AB_DEFAULTS["enabled"] is False
