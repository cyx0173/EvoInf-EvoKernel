from __future__ import annotations

import json
import types

import pytest

from hiker.bench.adapters.sol_execbench import provider as P


def _repo(tmp_path):
    base = tmp_path / "bench"
    d = base / "data" / "benchmark" / "L1"
    for n in ("001_alpha", "002_beta", "003_gamma", "__pycache__"):
        (d / n).mkdir(parents=True)
    return base


def test_list_tasks_include_exclude_limit(tmp_path):
    prov = P.SolExecBenchProvider(repo=_repo(tmp_path))
    assert prov.list_tasks({"categories": {"L1": {}}}) == [
        "L1/001_alpha", "L1/002_beta", "L1/003_gamma"]
    assert prov.list_tasks({"categories": {"L1": {"include": ["002_beta"]}}}) == ["L1/002_beta"]
    assert prov.list_tasks({"categories": {"L1": {"exclude": ["001_alpha"]}}}) == [
        "L1/002_beta", "L1/003_gamma"]
    assert prov.list_tasks({"categories": {"L1": {"limit": 2}}}) == [
        "L1/001_alpha", "L1/002_beta"]


def test_list_tasks_operators(tmp_path):
    prov = P.SolExecBenchProvider(repo=_repo(tmp_path))
    got = prov.list_tasks({"operators": [{"name": "L1/001_alpha"}, "L2/custom"]})
    assert "L2/custom" in got
    # operators already in categories are not duplicated (categories is empty here; this
    # only tests dedup)


def test_problem_dir(tmp_path):
    prov = P.SolExecBenchProvider(repo=_repo(tmp_path))
    pdir = prov.problem_dir("L1/001_alpha")
    assert pdir.name == "001_alpha"
    assert pdir.parent.name == "L1"


def test_materialize(tmp_path, monkeypatch):
    repo = _repo(tmp_path)
    pdir = repo / "data" / "benchmark" / "L1" / "001_alpha"
    (pdir / "definition.json").write_text(json.dumps(
        {"name": "alpha_def", "description": "an\n  attention   op"}))
    (pdir / "reference.py").write_text(
        "import torch\n\ndef get_inputs():\n    return [torch.randn(4)]\n\n"
        "def run(x):\n    return x * 2\n")

    monkeypatch.setattr(P, "load_ref_rows", lambda op: [1, 2, 3])
    monkeypatch.setattr(P, "detect_gpu", lambda: {"gpu_desc": "2× FakeGPU (SM103)",
                                                  "gpu_arch": "SM103", "gpu_note": ""})
    prov = P.SolExecBenchProvider(repo=repo)
    dest = tmp_path / "tasks" / "t1"
    prov.materialize("L1/001_alpha", dest,
                     budget_seconds=3600,
                     submit_policy={"max_submissions": 24, "min_interval_seconds": 180})

    man = json.loads((dest / "task" / "manifest.json").read_text())
    assert man["task_id"] == "L1/001_alpha"
    assert man["budget_seconds"] == 3600
    assert man["submit_policy"]["max_submissions"] == 24
    assert man["bench"]["n_workloads"] == 3
    assert man["bench"]["definition"] == "alpha_def"

    spec = (dest / "task" / "SPEC.md").read_text()
    assert "an attention op" in spec  # whitespace in the description is collapsed
    assert "24" in spec and "180" in spec
    assert "$HIKER_ROOT/skills/hiker-framework/SKILL.md" in spec
    assert "pre-check" in spec and "rc=6" in spec
    assert "Optional helper skills" in spec
    assert "2× FakeGPU (SM103)" in spec and "optimize for SM103" in spec
    assert "SM90" not in spec
    assert (dest / "submit" / "kernel.py").exists()
    assert (dest / "queue" / "pending").is_dir()


def test_materialize_keeps_non_python_deliverable(tmp_path, monkeypatch):
    """Resuming / forking a workspace whose deliverable became kernel.cu: must not write back the
    seed kernel.py or overwrite solution.json.

    Incident: the parent run deleted kernel.py in its CUDA stage, and the forked run got a
    reference-derived kernel.py written back on startup, with solution.json reset to pytorch.
    """
    repo = _repo(tmp_path)
    pdir = repo / "data" / "benchmark" / "L1" / "001_alpha"
    (pdir / "definition.json").write_text(json.dumps({"name": "alpha_def"}))
    (pdir / "reference.py").write_text("def run(x):\n    return x * 2\n")
    monkeypatch.setattr(P, "load_ref_rows", lambda op: [1])
    monkeypatch.setattr(P, "detect_gpu", lambda: {"gpu_desc": "x", "gpu_arch": "SM100",
                                                  "gpu_note": ""})
    prov = P.SolExecBenchProvider(repo=repo)

    dest = tmp_path / "tasks" / "cuda"
    (dest / "submit").mkdir(parents=True)
    sol = '{"spec": {"languages": ["cuda_cpp"], "entry_point": "kernel.cu::run"}}\n'
    (dest / "submit" / "solution.json").write_text(sol)
    (dest / "submit" / "kernel.cu").write_text("// lowered\n")
    prov.materialize("L1/001_alpha", dest)
    spec = (dest / "task" / "SPEC.md").read_text()
    assert "spec.entry_point" in spec and "kernel.cu::run" in spec
    assert not (dest / "submit" / "kernel.py").exists()
    assert (dest / "submit" / "solution.json").read_text() == sol

    fresh = tmp_path / "tasks" / "fresh"                # a new dir still gets the starting point
    prov.materialize("L1/001_alpha", fresh)
    assert (fresh / "submit" / "kernel.py").exists()
    assert "alpha_def" in (fresh / "submit" / "solution.json").read_text()


def test_materialize_missing_problem(tmp_path):
    prov = P.SolExecBenchProvider(repo=_repo(tmp_path))
    with pytest.raises(FileNotFoundError):
        prov.materialize("L1/nope", tmp_path / "d")


def _smi(monkeypatch, stdout=None, exc=None):
    def fake_run(cmd, **kw):
        assert cmd[0] == "nvidia-smi"
        if exc:
            raise exc
        return types.SimpleNamespace(stdout=stdout, returncode=0)
    monkeypatch.setattr(P.accel.subprocess, "run", fake_run)


def test_detect_gpu_blackwell_and_hopper(monkeypatch):
    """Use the reported model and derive architecture hints from compute capability."""
    _smi(monkeypatch, "NVIDIA Test GPU A, 10.3, 275040\n" * 8)
    g = P.detect_gpu()
    assert g["gpu_desc"] == "8× NVIDIA Test GPU A (Blackwell, SM103, 269GB)"
    assert g["gpu_arch"] == "SM103" and "tcgen05" in g["gpu_note"]
    _smi(monkeypatch, "NVIDIA Test GPU B, 9.0, 81559\nNVIDIA Test GPU B, 9.0, 81559\n")
    g = P.detect_gpu()
    assert g["gpu_desc"] == "2× NVIDIA Test GPU B (Hopper, SM90, 80GB)" and "WGMMA" in g["gpu_note"]


def test_detect_gpu_unknown_arch_and_failure(monkeypatch):
    _smi(monkeypatch, "Future GPU, 12.1, n/a\n")
    assert P.detect_gpu() == {"gpu_desc": "1× Future GPU (SM121)", "gpu_arch": "SM121",
                              "gpu_note": ""}
    for kw in ({"stdout": ""}, {"exc": OSError("no nvidia-smi")},
               {"exc": P.accel.subprocess.TimeoutExpired("nvidia-smi", 20)}):
        _smi(monkeypatch, **kw)
        g = P.detect_gpu()
        assert g["gpu_desc"].startswith("unknown") and g["gpu_arch"] == "the actual hardware"
