"""GPU queueing timeout -> rc=124.

`client.lease()` is a contextmanager; the TimeoutError after `wait_timeout` is raised only
**when entering the with**. client.gpu_run / daemon.handle used to put the except around the
`lease(...)` call, before the `with`, where nothing is ever raised -- dead code. Consequence:
on the host side (seed / broker) the exception bubbled up to the broker and the ticket got
`status=error` (for seed it ended the whole run); over the socket it fell into the daemon's
catch-all, rc=125.

Fully hermetic: leases are real flocks in a tmp directory (HIKER_GPU forces the GPU index,
no nvidia-smi query); runner.execute is stubbed and asserted never to be called.
"""

from __future__ import annotations

import contextlib
import fcntl
import os

import pytest
from test_evaluator_helpers import E, RefRow, _bench_task

from hiker.gpu_runner import client as C, daemon as D, runner as R


@pytest.fixture
def held_gpu(tmp_path, monkeypatch):
    """GPU 3's lease is held by someone else; record any call to execute."""
    monkeypatch.delenv("HIKER_GPU_SOCKET", raising=False)
    monkeypatch.setenv("HIKER_GPU_LEASE_DIR", str(tmp_path / "leases"))
    monkeypatch.setenv("HIKER_GPU", "3")
    fd = os.open(C.lease_dir() / "gpu3.lease", os.O_CREAT | os.O_RDWR, 0o644)
    fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    calls = []
    monkeypatch.setattr(R, "execute", lambda cmd, **kw: calls.append(cmd) or (0, False, None))
    yield calls
    os.close(fd)


def test_client_lease_timeout_returns_124(tmp_path, held_gpu):
    res = C.gpu_run(["python", "k.py"], cwd=tmp_path, wait_timeout=-1)
    assert res.rc == 124 and res.gpu is None and not res.timed_out
    assert "timed out waiting for a GPU lease" in res.error
    assert res.purpose == R.PURPOSE_EVAL   # report the purpose truthfully even without a GPU
    assert held_gpu == []                  # no GPU, no container


def test_daemon_lease_timeout_returns_124(tmp_path, held_gpu, monkeypatch):
    logs = []
    monkeypatch.setattr(D, "_ALLOW_ROOTS", [tmp_path.resolve()])
    monkeypatch.setattr(D, "_log", logs.append)
    r = D.handle({"cmd": ["python", "k.py"], "cwd": str(tmp_path), "wait_timeout": -1})
    assert r["rc"] == 124 and r["purpose"] == "eval"
    assert "timed out waiting for a GPU lease" in r["error"]
    assert held_gpu == []
    # Every "request" must be followed by a "done": checking that the two counts match
    # before restarting gpud relies on it
    assert any(m.startswith("request ") for m in logs)
    assert any(m.startswith("done gpu=- rc=124") for m in logs)


def test_timeout_inside_body_is_not_mistaken_for_lease_timeout(tmp_path, monkeypatch):
    """Only a TimeoutError on entering the with counts as a queueing timeout; one raised after
    getting a GPU propagates as usual and the lease is still released."""
    monkeypatch.delenv("HIKER_GPU_SOCKET", raising=False)
    released = []

    @contextlib.contextmanager
    def fake_lease(policy, **kw):
        try:
            yield 5
        finally:
            released.append(True)

    def boom(cmd, **kw):
        raise TimeoutError("inner")

    monkeypatch.setattr(C, "lease", fake_lease)
    monkeypatch.setattr(C.gpolicy, "snapshot", lambda g: {})
    monkeypatch.setattr(R, "execute", boom)
    with pytest.raises(TimeoutError, match="inner"):
        C.gpu_run(["true"], cwd=tmp_path)
    assert released == [True]


def test_evaluator_surfaces_lease_timeout(tmp_path, monkeypatch):
    """Without a GPU there is no eval.log: error must carry gpu_run's reason, otherwise
    rc=124 looks like a kernel timeout."""
    from hiker.gpu_runner.client import GpuRunResult

    td, _ = _bench_task(tmp_path)
    rows = [RefRow(0, {"n": 1}, 2.0, 1.0), RefRow(1, {"n": 2}, 2.0, 1.0)]
    monkeypatch.setattr(E, "load_ref_rows", lambda op: rows)
    err = "timed out waiting for a GPU lease (policy=LEAST_OCCUPIED, waited 3601s)."
    monkeypatch.setattr(E.gpu, "gpu_run", lambda cmd, **kw: GpuRunResult(
        rc=124, gpu=None, duration_s=0.0, error=err))
    res = E.SolExecBenchEvaluator(repo=tmp_path).evaluate(
        td, mode=E.MODE_QUICK_HEAD, fraction=1.0, out_dir=td / "evals" / "q")
    assert res.status == "error" and res.n_passed == 0
    assert "(rc=124)" in res.error
    assert "gpu_run: timed out waiting for a GPU lease" in res.error
