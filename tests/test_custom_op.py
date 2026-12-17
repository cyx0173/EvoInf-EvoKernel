"""Custom operator tasks: validation, baseline resolution, staging, provider, scoring,
evaluator and the `hiker op` CLI. Hermetic: gpu_run is faked, nothing touches a GPU."""

from __future__ import annotations

import json
import pathlib
import types

import pytest

from hiker.bench.adapters.sol_execbench import (
    custom_op as C,
    evaluator as E,
    provider as P,
    scoring,
)
from hiker.bench.adapters.sol_execbench.workloads import AlignmentError, RefRow
from hiker.cli import op as opcli
from hiker.gpu_runner.client import GpuRunResult

REF = '''import torch


def get_inputs(axes_and_scalars, device):
    return {"x": torch.zeros(axes_and_scalars["n"])}


def run(x):
    return x + 1
'''

_REAL_UPSTREAM = C._upstream_models   # captured before the autouse fixture patches it

BASELINE = '''def run(x):
    return x + 1  # the yardstick
'''


def _op(root: pathlib.Path, name="toy", *, n=3, timings=None, baseline=False, eval_py=False,
        workloads=None) -> pathlib.Path:
    d = root / name
    d.mkdir(parents=True)
    (d / "definition.json").write_text(json.dumps({
        "name": name, "axes": {"n": {"type": "var"}},
        "custom_inputs_entrypoint": "get_inputs",
        "inputs": {"x": {"shape": ["n"], "dtype": "float32"}},
        "outputs": {"y": {"shape": ["n"], "dtype": "float32"}},
    }))
    (d / "reference.py").write_text(REF)
    wl = workloads or [{"uuid": f"u{i}", "axes": {"n": 2 ** (i + 4)},
                        "inputs": {"x": {"type": "custom"}},
                        "tolerance": {"max_atol": 1e-5}} for i in range(n)]
    (d / "workload.jsonl").write_text("".join(json.dumps(w) + "\n" for w in wl))
    if timings is not None:
        (d / "timings.csv").write_text(timings)
    if baseline:
        (d / "baseline.py").write_text(BASELINE)
    if eval_py:
        (d / "eval.py").write_text("# custom evaluator\n")
    return d


@pytest.fixture(autouse=True)
def _no_upstream(monkeypatch):
    """Structural checks only by default; the upstream-schema path has its own test."""
    monkeypatch.setattr(C, "_upstream_models", lambda: None)


# --------------------------------------------------------------------------- validation

def test_check_accepts_minimal_op(tmp_path):
    warnings = C.check(_op(tmp_path))
    assert any("structural checks" in w for w in warnings)


@pytest.mark.parametrize("missing", C.REQUIRED_FILES)
def test_check_requires_the_three_files(tmp_path, missing):
    d = _op(tmp_path)
    (d / missing).unlink()
    with pytest.raises(ValueError, match=f"missing required file {missing}"):
        C.check(d)


def test_check_reports_every_error(tmp_path):
    d = _op(tmp_path, workloads=[
        {"uuid": "a", "axes": {"n": 1}, "inputs": {}, "tolerance": {"required_match_ratio": 0.9}},
        {"uuid": "a", "axes": {"n": 2}, "inputs": {}},
        {"axes": {"n": 3}, "inputs": {}},
    ])
    (d / "reference.py").write_text("def other():\n    pass\n")
    (d / "baseline.py").write_text("x = 1\n")
    with pytest.raises(ValueError) as e:
        C.check(d, name="bad name!")
    msg = str(e.value)
    for needle in ("op name", "top-level run", "get_inputs", "baseline.py must define",
                   "unique", "non-empty uuid", "required_match_ratio"):
        assert needle in msg, needle


@pytest.mark.parametrize("fname,content,needle", [
    ("definition.json", "{", "definition.json is not valid JSON"),
    ("workload.jsonl", "{\n", "workload.jsonl is not valid JSON"),
    ("reference.py", "def run(:\n", "reference.py does not parse"),
])
def test_check_parse_errors(tmp_path, fname, content, needle):
    d = _op(tmp_path)
    (d / fname).write_text(content)
    with pytest.raises(ValueError, match=needle):
        C.check(d)


def test_check_empty_workloads_and_bad_baseline_syntax(tmp_path):
    d = _op(tmp_path, baseline=True)
    (d / "workload.jsonl").write_text("")
    (d / "baseline.py").write_text("def run(:\n")
    with pytest.raises(ValueError) as e:
        C.check(d)
    assert "no workloads" in str(e.value) and "baseline.py does not parse" in str(e.value)


def test_check_warnings(tmp_path):
    d = _op(tmp_path, n=2, baseline=True, timings="workload,baseline_ms,sol_ms\n1,2.0,1.0\n2,3,\n")
    defn = json.loads((d / "definition.json").read_text())
    defn["reference"] = "something else"
    (d / "definition.json").write_text(json.dumps(defn))
    w = " | ".join(C.check(d))
    assert "sol_ms for 1/2" in w and "baseline.py is unused" in w and "reference.py wins" in w


def test_check_uses_upstream_schema_when_available(tmp_path, monkeypatch):
    class Bad:
        def __init__(self, **kw):
            raise ValueError("schema says no")

    class Ok:
        def __init__(self, **kw):
            pass

    monkeypatch.setattr(C, "_upstream_models", lambda: (Bad, Ok))
    with pytest.raises(ValueError, match="SOL-ExecBench schema: schema says no"):
        C.check(_op(tmp_path))
    monkeypatch.setattr(C, "_upstream_models", lambda: (Ok, Bad))
    with pytest.raises(ValueError, match=r"workload\.jsonl:1: schema says no"):
        C.check(_op(tmp_path, name="toy2"))
    monkeypatch.setattr(C, "_upstream_models", lambda: (Ok, Ok))
    assert C.check(_op(tmp_path, name="toy3")) == []


def test_real_upstream_models_accept_the_scaffold(tmp_path, monkeypatch):
    """The scaffold must pass SOL-ExecBench's own pydantic schema (needs the bench_repo
    sources; skipped when they are absent)."""
    monkeypatch.setattr(C, "_upstream_models", _REAL_UPSTREAM)
    if _REAL_UPSTREAM() is None:
        pytest.skip("SOL-ExecBench sources not available")
    assert C.check(C.scaffold(tmp_path / "s", "s")) == []


# --------------------------------------------------------------------------- timings

@pytest.mark.parametrize("body,needle", [
    ("workload,baseline_ms\nnope,1\n", "neither a 1-based line"),
    ("workload,baseline_ms\n9,1\n", "out of range"),
    ("workload,baseline_ms\n1,1\n1,2\n", "listed twice"),
    ("workload,baseline_ms\n1,-1\n", "must be > 0"),
])
def test_timings_errors(tmp_path, body, needle):
    d = _op(tmp_path, timings=body)
    with pytest.raises(ValueError, match=needle):
        C.read_timings(d, C.load_workloads(d))


def test_timings_by_uuid_and_blank_columns(tmp_path):
    d = _op(tmp_path, timings="workload,baseline_ms,sol_ms\nu2,4.0,\n1,,0.5\n")
    t = C.read_timings(d, C.load_workloads(d))
    assert t[3].baseline_ms == 4.0 and t[3].sol_ms is None
    assert t[1].baseline_ms is None and t[1].sol_ms == 0.5
    assert C.read_timings(_op(tmp_path, name="none"), []) == {}


# --------------------------------------------------------------------------- baseline / rows

def test_ref_rows_priority_recorded_then_measured(tmp_path):
    d = _op(tmp_path, n=2, timings="workload,baseline_ms,sol_ms\n1,2.0,1.0\n2,,0.5\n")
    task = tmp_path / "task-x"
    (task / "task").mkdir(parents=True)
    assert C.missing_baselines(d, task) == [2]
    with pytest.raises(AlignmentError, match="workload 2 has no baseline"):
        C.ref_rows(d, task)
    C.write_measured(task, {2: (3.0, C.SRC_BASELINE)})
    assert C.read_measured(task) == {2: (3.0, C.SRC_BASELINE)}
    assert C.missing_baselines(d, task) == []
    rows = C.ref_rows(d, task)
    assert [(r.workload_index, r.baseline_ms, r.sol_ms, r.baseline_source) for r in rows] == [
        (1, 2.0, 1.0, C.SRC_RECORDED), (2, 3.0, 0.5, C.SRC_BASELINE)]
    assert rows[0].axes == {"n": 16}
    # an explicit override wins over the frozen file (read-only task/ case)
    assert C.ref_rows(d, task, {2: (9.0, C.SRC_REFERENCE)})[1].baseline_ms == 9.0


def test_metric_and_summary(tmp_path):
    full = _op(tmp_path, n=2, timings="workload,baseline_ms,sol_ms\n1,2,1\n2,2,1\n",
               baseline=True)
    assert C.metric(full) == C.METRIC_SOL
    assert C.baseline_kind(full) == C.SRC_RECORDED
    assert C.summary(full)["baseline"] == "recorded (timings.csv)"
    part = _op(tmp_path, name="p", n=2, timings="workload,baseline_ms,sol_ms\n1,2,1\n",
               baseline=True, eval_py=True)
    assert C.metric(part) == C.METRIC_SPEEDUP
    assert C.baseline_kind(part) == C.SRC_BASELINE
    s = C.summary(part)
    assert "baseline.py" in s["baseline"] and "1 workloads recorded" in s["baseline"]
    assert s["evaluator"] == "eval.py (custom)"
    bare = _op(tmp_path, name="b")
    assert C.baseline_kind(bare) == C.SRC_REFERENCE
    assert C.summary(bare)["evaluator"] == "sol-execbench (stock)"
    assert "torch reference" in C.summary(bare)["baseline"]


def test_fingerprint_tracks_workloads_and_baseline(tmp_path):
    d = _op(tmp_path, baseline=True)
    f0 = C.baseline_fingerprint(d)
    (d / "baseline.py").write_text(BASELINE + "# changed\n")
    f1 = C.baseline_fingerprint(d)
    (d / "timings.csv").write_text("workload,sol_ms\n1,1\n")      # timings don't matter
    assert f0 != f1 == C.baseline_fingerprint(d)


# --------------------------------------------------------------------------- staging / scaffold

def test_stage_inlines_reference_and_hides_baseline(tmp_path):
    d = _op(tmp_path, baseline=True, eval_py=True, timings="workload,sol_ms\n1,1\n")
    defn = json.loads((d / "definition.json").read_text())
    defn["hf_id"] = ""
    (d / "definition.json").write_text(json.dumps(defn))
    (tmp_path / "dest").mkdir()
    (tmp_path / "dest" / "stale").write_text("x")
    out = C.stage(d, tmp_path / "dest")
    assert sorted(p.name for p in out.iterdir()) == [
        "definition.json", "eval.py", "reference.py", "timings.csv", "workload.jsonl"]
    staged = json.loads((out / "definition.json").read_text())
    assert staged["reference"] == REF and staged["hf_id"] is None


def test_scaffold_is_valid_and_refuses_nonempty(tmp_path):
    d = C.scaffold(tmp_path / "mine", "mine")
    assert json.loads((d / "definition.json").read_text())["name"] == "mine"
    C.check(d)
    with pytest.raises(FileExistsError):
        C.scaffold(d, "again")


def test_ops_root_listing(tmp_path, monkeypatch):
    monkeypatch.setenv("HIKER_OPS_ROOT", str(tmp_path / "ops"))
    assert C.categories() == [] and C.list_ops("Custom") == []
    _op(tmp_path / "ops" / "Custom", "a")
    (tmp_path / "ops" / "Custom" / "not-an-op").mkdir()
    assert C.categories() == ["Custom"] and C.list_ops("Custom") == ["a"]
    assert C.find("Custom/a") == (tmp_path / "ops" / "Custom" / "a").resolve()
    assert C.find("Custom/zz") is None and C.find("noslash") is None


# --------------------------------------------------------------------------- provider

@pytest.fixture
def ops(tmp_path, monkeypatch):
    monkeypatch.setenv("HIKER_OPS_ROOT", str(tmp_path / "ops"))
    monkeypatch.setattr(P, "detect_gpu", lambda: {"gpu_desc": "1x Fake", "gpu_arch": "SM100",
                                                  "gpu_note": ""})
    return tmp_path / "ops" / "Custom"


def test_provider_lists_and_materializes_custom_op(tmp_path, ops):
    _op(ops, "toy", n=2, baseline=True, timings="workload,baseline_ms,sol_ms\n1,,1\n2,,1\n")
    prov = P.SolExecBenchProvider(repo=tmp_path / "bench")
    assert prov.list_tasks({"categories": {"Custom": {}}}) == ["Custom/toy"]
    dest = tmp_path / "run" / "tasks" / "Custom__toy"
    prov.materialize("Custom/toy", dest)
    m = json.loads((dest / "task" / "manifest.json").read_text())
    b = m["bench"]
    assert b["kind"] == "custom" and b["metric"] == C.METRIC_SOL
    assert b["baseline_impl"] == C.SRC_BASELINE and b["evaluator"] == "sol-execbench"
    assert pathlib.Path(b["problem_dir"]) == (dest / "task" / "problem").resolve()
    assert not (dest / "task" / "problem" / "baseline.py").exists()
    assert m["objective"]["par"] == 0.5
    spec = (dest / "task" / "SPEC.md").read_text()
    assert "sol_score" in spec and "source is not shown to you" in spec
    assert (dest / "submit" / "kernel.py").exists()


def test_provider_speedup_spec_and_baseline_invalidation(tmp_path, ops):
    d = _op(ops, "toy")
    prov = P.SolExecBenchProvider(repo=tmp_path / "bench")
    dest = tmp_path / "t"
    prov.materialize("Custom/toy", dest)
    m = json.loads((dest / "task" / "manifest.json").read_text())
    assert m["bench"]["metric"] == C.METRIC_SPEEDUP and m["objective"]["par"] == 1.0
    assert m["bench"]["baseline_impl"] == C.SRC_REFERENCE and m["bench"]["baseline_src"] == ""
    assert "speedup over the\nbaseline" in (dest / "task" / "SPEC.md").read_text()
    C.write_measured(dest, {1: (1.0, C.SRC_REFERENCE)})
    prov.materialize("Custom/toy", dest)                    # unchanged op: keep the frozen file
    assert C.read_measured(dest)
    (d / "workload.jsonl").write_text((d / "workload.jsonl").read_text().replace("16", "17"))
    prov.materialize("Custom/toy", dest)                    # changed workloads: re-measure
    assert C.read_measured(dest) == {}


def test_provider_rejects_invalid_custom_op(tmp_path, ops):
    d = _op(ops, "toy")
    (d / "reference.py").write_text("x = 1\n")
    with pytest.raises(ValueError, match="top-level run"):
        P.SolExecBenchProvider(repo=tmp_path / "bench").materialize("Custom/toy", tmp_path / "t")


# --------------------------------------------------------------------------- scoring

def _tr(uuid, lat, status="PASSED"):
    return {"workload": {"uuid": uuid}, "evaluation": {"status": status,
                                                       "performance": {"latency_ms": lat}}}


def test_scoring_speedup_metric_without_sol():
    rows = [RefRow(1, {"n": 1}, 4.0, None, C.SRC_REFERENCE),
            RefRow(2, {"n": 2}, 4.0, None, C.SRC_REFERENCE)]
    by_uuid = {"a": rows[0], "b": rows[1]}
    res = scoring.score(rows, rows, [_tr("a", 2.0), _tr("b", 1.0, status="INCORRECT")],
                        by_uuid=by_uuid)
    assert res.metric == scoring.METRIC_SPEEDUP
    assert res.score_mean == pytest.approx((2.0 + 0.0) / 2)      # failure counts as 0
    assert res.speedup_vs_baseline_geomean == pytest.approx(2.0)
    assert res.speedup_vs_sol_geomean is None
    ok = res.rows[0]
    assert ok["sol_score"] == "" and ok["sol_ms"] == "" and ok["baseline_source"] == "reference"
    assert res.rows[1]["sol_score"] == "" and res.rows[1]["baseline_source"] == ""


def test_scoring_sol_metric_unchanged_and_partial_sol_falls_back():
    rows = [RefRow(1, {"n": 1}, 4.0, 1.0), RefRow(2, {"n": 2}, 4.0, 1.0)]
    res = scoring.score(rows, rows, [_tr("a", 4.0), _tr("b", 1.0)],
                        by_uuid={"a": rows[0], "b": rows[1]})
    assert res.metric == scoring.METRIC_SOL
    assert res.score_mean == pytest.approx((0.5 + 1.0) / 2)
    assert res.rows[0]["baseline_source"] == "csv"
    mixed = [RefRow(1, {"n": 1}, 4.0, 1.0), RefRow(2, {"n": 2}, 4.0, None)]
    res = scoring.score(mixed, mixed, [_tr("a", 2.0), _tr("b", 2.0)],
                        by_uuid={"a": mixed[0], "b": mixed[1]})
    assert res.metric == scoring.METRIC_SPEEDUP and res.score_mean == pytest.approx(2.0)
    assert res.to_json()["metric"] == "speedup"


# --------------------------------------------------------------------------- evaluator

def _custom_task(tmp_path, monkeypatch, **op_kw):
    monkeypatch.setenv("HIKER_OPS_ROOT", str(tmp_path / "ops"))
    monkeypatch.setattr(P, "detect_gpu", lambda: {"gpu_desc": "x", "gpu_arch": "SM100",
                                                  "gpu_note": ""})
    _op(tmp_path / "ops" / "Custom", "toy", **op_kw)
    (tmp_path / "data").mkdir(exist_ok=True)
    (tmp_path / "data" / "bench_config.json").write_text(
        json.dumps({"warmup_runs": 10, "iterations": 50, "benchmark_reference": True}))
    monkeypatch.setenv("HIKER_BENCH_CONFIG", str(tmp_path / "data" / "bench_config.json"))
    task = tmp_path / "run" / "tasks" / "Custom__toy"
    P.SolExecBenchProvider(repo=tmp_path / "bench").materialize("Custom/toy", task)
    return task.resolve()


def _fake_gpu(calls, lats, fail=()):
    """gpu_run stand-in: write one trace per workload line of the problem dir in the cmd."""
    def fake(cmd, **kw):
        calls.append((cmd, kw))
        out = pathlib.Path(cmd[cmd.index("-o") + 1])
        problem = pathlib.Path(cmd[cmd.index("--solution") - 1])
        with open(out, "w") as f:
            for ln in (problem / "workload.jsonl").read_text().splitlines():
                w = json.loads(ln)
                st = "INCORRECT_NUMERICAL" if w["uuid"] in fail else "PASSED"
                f.write(json.dumps({"workload": {"uuid": w["uuid"], "axes": w["axes"]},
                                    "evaluation": {"status": st, "performance": {
                                        "latency_ms": lats[w["uuid"]]}}}) + "\n")
        return GpuRunResult(rc=0, gpu=0, duration_s=1.0)
    return fake


def test_prepare_baseline_measures_freezes_and_hides(tmp_path, monkeypatch):
    task = _custom_task(tmp_path, monkeypatch, n=2, baseline=True,
                        timings="workload,baseline_ms,sol_ms\n1,5.0,1.0\n2,,1.0\n")
    calls = []
    monkeypatch.setattr(E.gpu, "gpu_run", _fake_gpu(calls, {"u0": 9.0, "u1": 4.0}))
    ev = E.SolExecBenchEvaluator(repo=tmp_path / "bench")
    m = ev.prepare_baseline(task)
    assert m == {2: (4.0, C.SRC_BASELINE)}                  # only the unrecorded workload
    assert C.read_measured(task) == m
    (cmd, kw), = calls
    assert cmd[0] == "sol-execbench" and kw["purpose"] == "eval"
    work = pathlib.Path(cmd[cmd.index("--solution") + 1]).parent.parent
    assert not (work / "submit").exists()                    # the baseline.py copy is gone
    cfg = json.loads((work / "bench_config.json").read_text())
    assert cfg["benchmark_reference"] is False and cfg["iterations"] == 50
    assert ev.prepare_baseline(task) == m and len(calls) == 1   # frozen: no re-measure


def test_prepare_baseline_errors(tmp_path, monkeypatch):
    task = _custom_task(tmp_path, monkeypatch, n=2)
    monkeypatch.setattr(E.gpu, "gpu_run", _fake_gpu([], {"u0": 1.0, "u1": 1.0}, fail={"u1"}))
    ev = E.SolExecBenchEvaluator(repo=tmp_path / "bench")
    with pytest.raises(RuntimeError, match=r"failed on workloads \[2\]"):
        ev.prepare_baseline(task)
    # baseline.py promised by the manifest but unreadable (e.g. inside the agent container)
    mf = task / "task" / "manifest.json"
    m = json.loads(mf.read_text())
    m["bench"].update(baseline_impl=C.SRC_BASELINE, baseline_src=str(tmp_path / "gone.py"))
    mf.write_text(json.dumps(m))
    with pytest.raises(RuntimeError, match="not readable here"):
        ev.prepare_baseline(task)
    assert ev.prepare_baseline(tmp_path / "nope") is None    # not a custom task


def test_evaluate_custom_op_end_to_end_with_custom_script(tmp_path, monkeypatch):
    task = _custom_task(tmp_path, monkeypatch, n=2, eval_py=True)
    calls = []
    monkeypatch.setattr(E.gpu, "gpu_run", _fake_gpu(calls, {"u0": 2.0, "u1": 2.0}))
    ev = E.SolExecBenchEvaluator(repo=tmp_path / "bench")
    res = ev.evaluate(task, mode=E.MODE_FULL, out_dir=task / "evals" / "full")
    assert len(calls) == 2                                   # baseline (reference), then eval
    script = str(task / "task" / "problem" / "eval.py")
    assert all(c[0][:2] == ["python3", script] for c in calls)
    # the seed's own timing is the baseline here, so speedup = 1.0
    assert res.metric == "speedup" and res.score_mean == pytest.approx(1.0)
    assert C.read_measured(task)[1][1] == C.SRC_REFERENCE


def test_evaluate_custom_op_read_only_task_uses_in_memory_baseline(tmp_path, monkeypatch):
    task = _custom_task(tmp_path, monkeypatch, n=1)
    monkeypatch.setattr(E.gpu, "gpu_run", _fake_gpu([], {"u0": 3.0}))
    monkeypatch.setattr(C, "write_measured", lambda *a, **k: (_ for _ in ()).throw(OSError()))
    res = E.SolExecBenchEvaluator(repo=tmp_path / "bench").evaluate(
        task, mode=E.MODE_FULL, out_dir=task / "evals" / "ro")
    assert res.status == "ok" and res.score_mean == pytest.approx(1.0)


def test_bench_cmd_stock_vs_script(tmp_path):
    ev = E.SolExecBenchEvaluator(repo=tmp_path)
    p, t, c, o = (tmp_path / x for x in ("p", "t", "c.json", "o.jsonl"))
    assert ev._bench_cmd(p, t, c, 60, o)[:2] == ["sol-execbench", str(p)]
    cmd = ev._bench_cmd(p, t, c, 60, o, script=tmp_path / "eval.py", solution=tmp_path / "s.json")
    assert cmd[:3] == ["python3", str(tmp_path / "eval.py"), str(p)]
    assert cmd[cmd.index("--solution") + 1] == str(tmp_path / "s.json")
    assert E.SolExecBenchEvaluator._eval_script({"bench": {"kind": "sol_execbench"}}, p) is None


# --------------------------------------------------------------------------- CLI

def _ns(**kw):
    return types.SimpleNamespace(**kw)


def test_cli_init_check_add_list(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("HIKER_OPS_ROOT", str(tmp_path / "ops"))
    src = tmp_path / "work" / "myop"
    assert opcli.cmd_init(_ns(dir=str(src), name=None)) == 0
    assert opcli.cmd_init(_ns(dir=str(src), name=None)) == 2          # not empty
    assert opcli.cmd_check(_ns(dir=str(src))) == 0
    assert "metric     speedup" in capsys.readouterr().out
    assert opcli.cmd_list(_ns()) == 0 and "no custom ops" in capsys.readouterr().out

    add = {"dir": str(src), "category": "Custom", "name": None, "force": False}
    assert opcli.cmd_add(_ns(**add)) == 0
    assert (tmp_path / "ops" / "Custom" / "myop" / "reference.py").exists()
    assert opcli.cmd_add(_ns(**add)) == 2                              # exists
    assert opcli.cmd_add(_ns(**{**add, "force": True})) == 0
    assert opcli.cmd_add(_ns(**{**add, "dir": str(tmp_path / "ops" / "Custom" / "myop")})) == 0
    assert opcli.cmd_add(_ns(**{**add, "category": "L1"})) == 2        # reserved
    assert opcli.cmd_add(_ns(**{**add, "category": "bad/cat"})) == 2
    capsys.readouterr()
    assert opcli.cmd_list(_ns()) == 0 and "Custom/myop" in capsys.readouterr().out

    (src / "reference.py").write_text("x = 1\n")
    assert opcli.cmd_check(_ns(dir=str(src))) == 1
    assert opcli.cmd_add(_ns(**{**add, "force": True})) == 1


def test_cli_registers_op_subcommands():
    from hiker.cli.main import build_parser
    a = build_parser().parse_args(["op", "add", "d", "--category", "X"])
    assert a.func is opcli.cmd_add and a.category == "X"
