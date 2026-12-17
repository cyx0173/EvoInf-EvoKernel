from __future__ import annotations

import pytest

from hiker.orchestrator import plan


def test_parse_duration():
    assert plan.parse_duration(None) == 7200.0
    assert plan.parse_duration(None, default=5) == 5.0
    assert plan.parse_duration(90) == 90.0
    assert plan.parse_duration("7200") == 7200.0
    assert plan.parse_duration("2h") == 7200.0
    assert plan.parse_duration("45m") == 2700.0
    assert plan.parse_duration("30s") == 30.0
    assert plan.parse_duration("1d") == 86400.0
    assert plan.parse_duration("1.5h") == 5400.0


def test_parse_duration_invalid():
    with pytest.raises(ValueError):
        plan.parse_duration("banana")


def test_dir_name_for():
    assert plan.dir_name_for("L1/001_foo") == "L1__001_foo"


def test_load_secrets(tmp_path, monkeypatch):
    monkeypatch.delenv("DEMO_KEY", raising=False)
    monkeypatch.delenv("KEPT", raising=False)
    (tmp_path / "secrets.env").write_text(
        "# comment\n\nDEMO_KEY=sk-abc\nexport OTHER=1\nnoequals\nKEPT=new\n")
    monkeypatch.setenv("KEPT", "old")  # existing value is not overridden
    loaded = plan.load_secrets(tmp_path)
    assert "DEMO_KEY" in loaded
    import os
    assert os.environ["DEMO_KEY"] == "sk-abc"
    assert os.environ["OTHER"] == "1"
    assert os.environ["KEPT"] == "old"


def test_load_secrets_missing_file(tmp_path):
    assert plan.load_secrets(tmp_path) == []


def _mk_bench(tmp_path):
    for name in ("001_alpha", "002_beta", "003_gamma", "__pycache__"):
        (tmp_path / "bench" / "data" / "benchmark" / "L1" / name).mkdir(parents=True)
    return tmp_path / "bench"


def test_runplan_properties(tmp_path, monkeypatch):
    bench = _mk_bench(tmp_path)
    monkeypatch.setenv("HIKER_BENCH_REPO", str(bench))
    run_dir = tmp_path / "run"
    run_dir.mkdir()
    (run_dir / "run.yaml").write_text(
        "select:\n  categories:\n    L1: {limit: 2}\n"
        "  budget: 1h\n"
        "flow:\n  name: fix_across_workloads\n  agents:\n    - {name: a, model: m}\n"
        "parallel: {tasks: 3, evals: 2}\n"
        "gate: {eps: 0.01}\n"
        "gpu: {policy: NOT_OCCUPIED, gpus: [2, 3, 4, 5]}\n"
        "submit: {max_submissions: 9}\n"
        "eval: {abab: true, jitter_tol: 0.2, max_retest: 4, per_workload_timeout: 1500}\n")
    p = plan.load(run_dir / "run.yaml")
    assert [t.task_id for t in p.tasks] == ["L1/001_alpha", "L1/002_beta"]
    assert all(t.budget_seconds == 3600 for t in p.tasks)
    assert p.flow_name == "fix_across_workloads"
    assert p.parallel_tasks == 3 and p.parallel_evals == 2
    assert p.gate_cfg == {"eps": 0.01}
    assert p.gpu_policy == "NOT_OCCUPIED"
    assert p.gpu_gpus == {2, 3, 4, 5}
    assert p.submit_policy["max_submissions"] == 9
    assert p.submit_policy["min_interval_seconds"] == 120  # default
    ab = p.eval_ab
    assert ab["enabled"] and ab["jitter_tol"] == 0.2 and ab["max_retest"] == 4
    assert p.eval_per_workload_timeout == 1500


def test_load_operators_and_defaults(tmp_path, monkeypatch):
    bench = _mk_bench(tmp_path)
    monkeypatch.setenv("HIKER_BENCH_REPO", str(bench))
    run_dir = tmp_path / "run"
    run_dir.mkdir()
    (run_dir / "run.yaml").write_text(
        "select:\n  operators:\n    - {name: L1/003_gamma, budget: 30m}\n    - L1/001_alpha\n"
        "flow: {name: predict_then_calibrate, agents: [{name: a, model: m}]}\n")
    p = plan.load(run_dir / "run.yaml")
    ids = [t.task_id for t in p.tasks]
    assert "L1/003_gamma" in ids and "L1/001_alpha" in ids
    g = next(t for t in p.tasks if t.task_id == "L1/003_gamma")
    assert g.budget_seconds == 1800
    # default submit_policy / gpu_policy
    assert p.gpu_policy == "LEAST_OCCUPIED"
    assert p.gpu_gpus is None  # unset = all GPUs
    assert p.submit_policy["max_submissions"] == 50
    assert p.eval_per_workload_timeout == 600  # unset = official CLI default


def test_bad_gpu_range_fails_at_load(tmp_path, monkeypatch):
    monkeypatch.setenv("HIKER_BENCH_REPO", str(_mk_bench(tmp_path)))
    run_dir = tmp_path / "run"
    run_dir.mkdir()
    (run_dir / "run.yaml").write_text(
        "select:\n  operators: [L1/001_alpha]\n"
        "flow: {name: ralph_loop, agents: [{name: a, model: m}]}\n"
        "gpu: {gpus: 2-5}\n")
    with pytest.raises(ValueError, match="GPU range"):
        plan.load(run_dir / "run.yaml")


def test_flow_name_missing_raises(tmp_path, monkeypatch):
    monkeypatch.setenv("HIKER_BENCH_REPO", str(_mk_bench(tmp_path)))
    run_dir = tmp_path / "run"
    run_dir.mkdir()
    (run_dir / "run.yaml").write_text(
        "select: {categories: {L1: {limit: 1}}}\nflow: {agents: [{name: a, model: m}]}\n")
    p = plan.load(run_dir / "run.yaml")
    with pytest.raises(ValueError):
        _ = p.flow_name


def test_load_empty_select_raises(tmp_path, monkeypatch):
    monkeypatch.setenv("HIKER_BENCH_REPO", str(_mk_bench(tmp_path)))
    run_dir = tmp_path / "run"
    run_dir.mkdir()
    (run_dir / "run.yaml").write_text(
        "select: {categories: {L1: {include: [nonexistent]}}}\nflow: {name: x}\n")
    with pytest.raises(ValueError):
        plan.load(run_dir / "run.yaml")


def test_load_accepts_dir(tmp_path, monkeypatch):
    monkeypatch.setenv("HIKER_BENCH_REPO", str(_mk_bench(tmp_path)))
    run_dir = tmp_path / "run"
    run_dir.mkdir()
    (run_dir / "run.yaml").write_text(
        "select: {categories: {L1: {limit: 1}}}\nflow: {name: x, agents: [{name: a, model: m}]}\n")
    p = plan.load(run_dir)  # a directory works too
    assert len(p.tasks) == 1
    plan.write_plan(p)
    assert (run_dir / "plan.tsv").exists()


# ---- flow.dir normalization: relative paths anchor at the run dir, not the cwd ----

def test_normalize_flow_dir_relative_anchors_to_run_dir(tmp_path, monkeypatch):
    run_dir = tmp_path / "runs" / "260921-000000-flame_chase"
    run_dir.mkdir(parents=True)
    # cwd deliberately elsewhere: if relative paths were resolved against cwd, this
    # assertion would fail
    monkeypatch.chdir(tmp_path)
    cfg = {"flow": {"name": "flame_chase", "dir": "flow"}}
    plan.normalize_flow_dir(cfg, run_dir)
    assert cfg["flow"]["dir"] == str((run_dir / "flow").resolve())


def test_normalize_flow_dir_absolute_kept_and_resolved(tmp_path):
    run_dir = tmp_path / "run"
    run_dir.mkdir()
    target = tmp_path / "elsewhere" / "flow"
    target.mkdir(parents=True)
    cfg = {"flow": {"dir": str(tmp_path / "elsewhere" / ".." / "elsewhere" / "flow")}}
    plan.normalize_flow_dir(cfg, run_dir)
    assert cfg["flow"]["dir"] == str(target.resolve())   # `..` stripped


def test_normalize_flow_dir_expands_user(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    cfg = {"flow": {"dir": "~/myflow"}}
    plan.normalize_flow_dir(cfg, tmp_path / "run")
    assert cfg["flow"]["dir"] == str((tmp_path / "myflow").resolve())


@pytest.mark.parametrize("cfg", [
    {},                                   # no flow section
    {"flow": None},                       # empty flow section
    {"flow": "flame_chase"},              # flow section not a dict (a typo must not crash)
    {"flow": {"name": "x"}},              # no dir: use in-repo flows/<name>
    {"flow": {"name": "x", "dir": ""}},   # empty dir, same as above
])
def test_normalize_flow_dir_noop_cases(cfg, tmp_path):
    before = repr(cfg)
    plan.normalize_flow_dir(cfg, tmp_path)
    assert repr(cfg) == before


def test_load_normalizes_flow_dir_end_to_end(tmp_path, monkeypatch):
    """With `dir: flow` in run.yaml, the launcher must get an absolute path after load()."""
    monkeypatch.setenv("HIKER_BENCH_REPO", str(_mk_bench(tmp_path)))
    run_dir = tmp_path / "run"
    (run_dir / "flow" / "prompts").mkdir(parents=True)
    (run_dir / "run.yaml").write_text(
        "select: {categories: {L1: {limit: 1}}}\n"
        "flow: {name: flame_chase, dir: flow, agents: [{name: a, model: m}]}\n")
    monkeypatch.chdir(tmp_path)  # cwd != run dir
    p = plan.load(run_dir)
    assert p.flow_cfg["dir"] == str((run_dir / "flow").resolve())



def test_parse_switch():
    # YAML 1.1 reads bare on/off as bool and quoted ones as strings: both are accepted
    for v in (True, "on", "ON", " true ", "yes", "1", 1):
        assert plan.parse_switch(v, key="k") is True
    for v in (False, "off", "Off", "false", "no", "0", 0):
        assert plan.parse_switch(v, key="k") is False
    assert plan.parse_switch(None, key="k") is False
    assert plan.parse_switch(None, key="k", default=True) is True
    with pytest.raises(ValueError, match="only accepts on / off"):
        plan.parse_switch("maybe", key="memory_sharing")


def _memory_run(tmp_path, monkeypatch, extra: str):
    monkeypatch.setenv("HIKER_BENCH_REPO", str(_mk_bench(tmp_path)))
    run_dir = tmp_path / "run"
    run_dir.mkdir()
    (run_dir / "run.yaml").write_text(
        "select:\n  operators: [L1/001_alpha]\n"
        "flow: {name: ralph_loop, agents: [{name: a, model: m}]}\n" + extra)
    return run_dir / "run.yaml"


@pytest.mark.parametrize("extra,want", [
    ("", False),                          # unset = off (as before)
    ("memory_sharing: on\n", True),       # bare on (YAML reads it as True)
    ("memory_sharing: 'on'\n", True),
    ("memory_sharing: off\n", False),
    ("memory_sharing: false\n", False),
])
def test_memory_sharing_switch(tmp_path, monkeypatch, extra, want):
    assert plan.load(_memory_run(tmp_path, monkeypatch, extra)).memory_sharing is want


@pytest.mark.parametrize("extra,match", [
    ("memory_sharing: sometimes\n", "only accepts on / off"),
    # a mangled key name would silently fall back to off = quietly changed experimental
    # condition; fail before the run
    ("memory sharing: on\n", "should be written as memory_sharing"),
    ("memory-sharing: on\n", "should be written as memory_sharing"),
    ("Memory_Sharing: on\n", "should be written as memory_sharing"),
])
def test_memory_sharing_typos_fail_at_load(tmp_path, monkeypatch, extra, match):
    with pytest.raises(ValueError, match=match):
        plan.load(_memory_run(tmp_path, monkeypatch, extra))


def test_eval_bb_passthrough(tmp_path):
    """eval.bb must flow from run.yaml all the way to the evaluator; off by default, old
    run.yaml behavior unchanged."""
    from hiker.orchestrator import plan as P
    d = tmp_path / "r"
    (d).mkdir()
    base = ("select: {operators: [L1/001_x], budget: 1h}\n"
            "flow: {name: ralph_loop, agents: [{name: a, model: m}]}\n")
    (d / "run.yaml").write_text(base + "eval: {abab: true, bb: true}\n")
    assert P.load(d).eval_ab["bb"] is True
    (d / "run.yaml").write_text(base + "eval: {abab: true}\n")
    assert P.load(d).eval_ab["bb"] is False
    (d / "run.yaml").write_text(base)
    assert P.load(d).eval_ab == {"enabled": False, "bb": False,
                                 "jitter_tol": 0.15, "max_retest": 2}
