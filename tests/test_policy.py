from __future__ import annotations

import pytest

from hiker.gpu_runner import accel, policy


def test_gpu_info_occupied():
    assert policy.GpuInfo(0, 1000, 2000, 80000, 10, n_procs=1).occupied
    assert policy.GpuInfo(0, 1000, 2000, 80000, 10, n_procs=0).occupied  # mem>1024
    assert not policy.GpuInfo(0, 79000, 500, 80000, 0, n_procs=0).occupied


_SMI = (
    "0, 79000, 500, 80000, 0\n"
    "1, 40000, 40000, 80000, 55\n"
    "2, 70000, 9000, 80000, 5\n"
)
_UUIDS = "0, GPU-aaa\n1, GPU-bbb\n2, GPU-ccc\n"
_PROCS = "GPU-bbb, 12345\n"


@pytest.fixture
def fake_smi(monkeypatch):
    """Pin the NVIDIA backend and feed it canned nvidia-smi output."""
    def _run(cmd, timeout=30):
        joined = " ".join(cmd)
        if "utilization.gpu" in joined:
            return _SMI
        if "uuid" in joined and "compute-apps" not in joined:
            return _UUIDS
        if "compute-apps" in joined:
            return _PROCS
        return ""
    monkeypatch.setattr(accel, "_run", _run)
    monkeypatch.setattr(accel, "_CACHED", accel.NvidiaBackend())


def test_query(fake_smi):
    gpus = policy.query()
    assert [g.index for g in gpus] == [0, 1, 2]
    assert gpus[1].n_procs == 1  # GPU-bbb has one compute app


def test_candidates_least_occupied_sorted(fake_smi):
    c = policy.candidates(policy.LEAST_OCCUPIED)
    assert [g.index for g in c] == [0, 2, 1]  # by free memory, descending


def test_candidates_not_occupied_filters(fake_smi):
    c = policy.candidates(policy.NOT_OCCUPIED)
    idxs = [g.index for g in c]
    assert 1 not in idxs  # has a process
    assert 0 in idxs      # idle


def test_candidates_exclude(fake_smi):
    c = policy.candidates(policy.LEAST_OCCUPIED, exclude={0})
    assert 0 not in [g.index for g in c]


def test_candidates_unknown_policy(fake_smi):
    with pytest.raises(ValueError):
        policy.candidates("WHATEVER")


def test_snapshot(fake_smi):
    s = policy.snapshot(2)
    assert s["gpu"] == 2 and s["mem_free_mb"] == 70000
    assert policy.snapshot(99) == {"gpu": 99}  # does not exist


def test_query_handles_garbage(monkeypatch):
    monkeypatch.setattr(accel, "_run", lambda cmd, timeout=30: "garbage line\n1,2,3\n")
    monkeypatch.setattr(accel, "_CACHED", accel.NvidiaBackend())
    assert policy.query() == []  # no line parses into 5 columns


def test_query_uses_detected_backend(monkeypatch):
    """policy only talks to the accelerator layer, so a non-NVIDIA host just works."""
    class Fake(accel.AccelBackend):
        name = "fake"
        def query(self):
            return [accel.CardInfo(0, 10, 0, 10, 0), accel.CardInfo(1, 20, 0, 20, 0)]
        def describe(self):
            return None
        def docker_device_args(self, index):
            return []
    monkeypatch.setattr(accel, "_CACHED", Fake())
    assert [g.index for g in policy.candidates(policy.LEAST_OCCUPIED)] == [1, 0]
def test_run_swallows_errors(monkeypatch):
    def boom(*a, **k):
        raise OSError("no nvidia-smi")
    monkeypatch.setattr(accel.subprocess, "run", boom)
    assert accel._run(["nvidia-smi"]) == ""


# ---- GPU range: explicit argument only, no environment variable ----
def test_parse_gpus():
    for empty in (None, "", "  "):
        assert policy.parse_gpus(empty) is None
    assert policy.parse_gpus("2,3,4,5") == {2, 3, 4, 5}
    assert policy.parse_gpus(" 2, 5,") == {2, 5}
    assert policy.parse_gpus([2, 3, 4, 5]) == {2, 3, 4, 5}   # run.yaml list form
    assert policy.parse_gpus(3) == {3}
    for bad in ("a,b", "2;3", "-1", ",", "2-5", [], [2, "3"], [True], True, 1.5, {"a": 1}):
        with pytest.raises(ValueError, match="GPU range"):
            policy.parse_gpus(bad)
    assert policy.describe(None) == "all" and policy.describe({5, 2}) == "2,5"


def test_candidates_respect_allow(fake_smi, monkeypatch):
    monkeypatch.setenv("HIKER_GPUS", "0")  # the old env var no longer has any effect
    assert [g.index for g in policy.candidates(policy.LEAST_OCCUPIED, allow={1, 2})] == [2, 1]
    # GPU 2 already has 9G of memory in use
    assert [g.index for g in policy.candidates(policy.NOT_OCCUPIED, allow={1, 2})] == []
    # no existing GPU in the range -> queue and wait, no fallback
    assert policy.candidates(policy.LEAST_OCCUPIED, allow={7}) == []
    assert len(policy.candidates(policy.LEAST_OCCUPIED)) == len(policy.query())
