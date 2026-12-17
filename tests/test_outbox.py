"""Read-only ledger + outbox.

Inside the agent container ledger/ queue/ task/ are read-only, so `hiker selftest` /
`submit` post requests instead and the host records/enqueues on their behalf. Invariants
pinned here:
  * on intake the host **re-checks quota/interval**; fields forged by the agent
    (task_id / ticket / enqueued_at) have no effect;
  * a client-side timeout with "withdrawal succeeded" = definitely not enqueued (host
    claim and withdrawal race on the same file and only one can win);
  * the read-only overlays of the agent and exec containers really land in argv, and the
    container side fails closed (--mount) when a source is missing.
All hermetic: git uses tmp repos, docker / GPU are never touched.
"""

from __future__ import annotations

import csv
import json
import os
import types

import pytest

from hiker.bench.contract import EvalResult
from hiker.cli import main
from hiker.flow import vcs
from hiker.gpu_runner import runner as R
from hiker.infra import container as C
from hiker.orchestrator import ledger
from hiker.submit import broker as B, outbox as O, queue as q

MAN = {"task_id": "L1/999_demo",
       "submit_policy": {"max_submissions": 2, "min_interval_seconds": 0}}


@pytest.fixture
def repo_task(task_dir):
    (task_dir / "task" / "manifest.json").write_text(json.dumps(MAN))
    vcs.init_repo(task_dir / "submit")
    (task_dir / "submit" / "kernel.py").write_text("v = 2\n")
    return task_dir


def _head(td):
    return vcs.head(td / "submit")


def _rows(td):
    with open(ledger.selftest_path(td)) as f:
        return list(csv.DictReader(f))


# ---------------------------------------------------------------- host intake
def test_ingest_selftest_row(repo_task):
    O.post_selftest(repo_task, {"task_id": "x", "status": "ok", "n_passed": 4, "bogus": 1})
    assert O.ingest(repo_task) == 1
    rows = _rows(repo_task)
    assert rows[-1]["status"] == "ok" and "bogus" not in rows[-1]
    assert list((repo_task / "outbox" / O.SELFTEST).iterdir()) == []
    assert O.ingest(repo_task) == 0  # idempotent


def test_ingest_submit_enqueues_with_host_fields(repo_task):
    c = _head(repo_task)
    rid = O.post_submit(repo_task, {
        "commit": c, "msg": "m" * 900, "agent": "large_model",
        "precheck": {"n_passed": 4, "n_total": 4},
        # forged fields: none of them may end up in the ticket
        "task_id": "L9/evil", "ticket": "t-9999-evil", "enqueued_at": "2000-01-01T00:00:00Z",
    })
    logs = []
    assert O.ingest(repo_task, log=logs.append) == 1
    pend = q.list_pending(repo_task)
    assert len(pend) == 1
    job = pend[0]
    assert job["task_id"] == "L1/999_demo" and job["ticket"] != "t-9999-evil"
    assert job["enqueued_at"] != "2000-01-01T00:00:00Z" and job["via"] == "outbox"
    assert len(job["msg"]) == 500 and job["commit_ts"]
    reply = O.await_reply(repo_task, rid, timeout=1, poll=0.01)
    assert reply == {"ok": True, "ticket": job["ticket"], "quota": [0, 2]}
    assert "enqueued" in logs[0]


def test_ingest_submit_rechecks_quota_on_host(repo_task):
    """The agent-side check can be skipped (writing the outbox directly); the host-side
    check cannot."""
    for i in range(2):
        q.enqueue(repo_task, {"commit": f"c{i}"})
    rid = O.post_submit(repo_task, {"commit": _head(repo_task)})
    O.ingest(repo_task)
    assert len(q.list_pending(repo_task)) == 2
    r = O.await_reply(repo_task, rid, timeout=1, poll=0.01)
    assert r["ok"] is False and "quota exhausted" in r["error"]


@pytest.mark.parametrize("req", [
    {"commit": "0" * 40},          # well-formed but not in the repo
    {"commit": "HEAD"},            # not a 40-char sha: a ref name must not be resolved by the host
    {"commit": ""},
    ["not", "a", "dict"],
])
def test_ingest_submit_rejects_bad_requests(repo_task, req):
    rid = O.post_submit(repo_task, {})
    (repo_task / "outbox" / O.SUBMIT / f"{rid}.json").write_text(json.dumps(req))
    O.ingest(repo_task)
    assert q.list_pending(repo_task) == []
    assert O.await_reply(repo_task, rid, timeout=1, poll=0.01)["ok"] is False


def test_ingest_without_outbox_is_noop(task_dir):
    assert O.ingest(task_dir) == 0


# ---------------------------------------------------------------- client awaiting reply
def test_await_reply_withdraws_when_host_absent(repo_task):
    rid = O.post_submit(repo_task, {"commit": _head(repo_task)})
    assert O.await_reply(repo_task, rid, timeout=0, poll=0.01) is None
    assert not (repo_task / "outbox" / O.SUBMIT / f"{rid}.json").exists()
    O.ingest(repo_task)          # host is late: request already withdrawn, must not enqueue
    assert q.list_pending(repo_task) == []


def test_await_reply_unknown_when_claimed_without_reply(repo_task, monkeypatch):
    monkeypatch.setattr(O, "CLAIMED_GRACE_S", 0)
    rid = O.post_submit(repo_task, {"commit": _head(repo_task)})
    f = repo_task / "outbox" / O.SUBMIT / f"{rid}.json"
    os.rename(f, f.with_suffix(".claimed"))   # host claimed it but has not written a reply yet
    assert O.await_reply(repo_task, rid, timeout=0, poll=0.01) == {"ok": None}


def test_is_direct_follows_ledger_writability(task_dir, monkeypatch):
    assert O.is_direct(task_dir)
    monkeypatch.setattr(O.os, "access", lambda p, mode: False)
    assert not O.is_direct(task_dir)


# ---------------------------------------------------------------- CLI via outbox
def _fake_evaluate(monkeypatch, passed=4):
    def fake(self, root, **kw):
        return EvalResult(status="ok", mode=kw["mode"], n_passed=passed, n_total=4,
                          score_mean=0.4, latency_geomean_ms=1.0, speedup_vs_sol_geomean=0.2)
    monkeypatch.setattr(main.SolExecBenchEvaluator, "evaluate", fake)


def _args(td, **kw):
    a = {"task_dir": str(td), "message": "try", "wait": False, "timeout": 5,
         "precheck": "quick", "precheck_timeout": 60, "policy": "LEAST_OCCUPIED", **kw}
    return types.SimpleNamespace(**a)


@pytest.fixture
def in_container(monkeypatch):
    """Simulate the agent container: read-only ledger. Host intake is an ingest call
    injected before await_reply in place of the broker thread."""
    monkeypatch.setattr(O, "is_direct", lambda td: False)
    real = O.await_reply

    def host_then_wait(td, rid, timeout, poll=1.0):
        O.ingest(td)
        return real(td, rid, timeout=1, poll=0.01)

    return host_then_wait


def test_cli_submit_via_outbox(repo_task, monkeypatch, in_container, capsys):
    monkeypatch.setattr(main.outbox, "await_reply", in_container)
    _fake_evaluate(monkeypatch)
    assert main.cmd_submit(_args(repo_task)) == 0
    pend = q.list_pending(repo_task)
    assert len(pend) == 1 and pend[0]["via"] == "outbox"
    assert pend[0]["precheck"]["n_passed"] == 4
    # the precheck selftest row also reached the ledger via the outbox (processed before
    # the submit request)
    row = _rows(repo_task)[-1]
    assert row["msg"] == "submit precheck: try" and row["commit"] == pend[0]["commit"]
    out = capsys.readouterr().out
    assert f"ticket={pend[0]['ticket']}" in out and "quota: 0/2" in out
    # the client's lock lives in the outbox (queue/.quota.lock is the one taken by the
    # simulated host intake above)
    assert (repo_task / "outbox" / O.SUBMIT / ".quota.lock").exists()


def test_cli_submit_outbox_rejected_by_host(repo_task, monkeypatch, in_container, capsys):
    monkeypatch.setattr(main.outbox, "await_reply", in_container)
    _fake_evaluate(monkeypatch)
    real_check = main._quota_check
    calls = []

    # agent side passes, host rejects -- simulates quota used up between the two checks
    def agent_side_ok(td, m):
        calls.append(1)
        return ((0, 2), None) if len(calls) <= 2 else real_check(td, m)

    monkeypatch.setattr(main, "_quota_check", agent_side_ok)
    for i in range(2):
        q.enqueue(repo_task, {"commit": f"c{i}"})
    assert main.cmd_submit(_args(repo_task)) == 4
    assert "quota exhausted" in capsys.readouterr().err


def test_cli_submit_outbox_no_host(repo_task, monkeypatch, capsys):
    monkeypatch.setattr(O, "is_direct", lambda td: False)
    monkeypatch.setattr(main, "OUTBOX_REPLY_TIMEOUT", 0)
    _fake_evaluate(monkeypatch)
    assert main.cmd_submit(_args(repo_task)) == 7
    err = capsys.readouterr().err
    assert "not enqueued, quota not charged" in err
    assert q.list_pending(repo_task) == []
    assert list((repo_task / "outbox" / O.SUBMIT).glob("*.json")) == []


def test_cli_selftest_via_outbox(repo_task, monkeypatch):
    monkeypatch.setattr(O, "is_direct", lambda td: False)
    _fake_evaluate(monkeypatch)
    a = types.SimpleNamespace(task_dir=str(repo_task), full=False, random=None, fraction=0.25,
                              seed=None, abab=False, jitter_tol=0.15, max_retest=2,
                              policy="LEAST_OCCUPIED", timeout=60, msg="m", json=False)
    assert main.cmd_selftest(a) == 0
    assert not ledger.selftest_path(repo_task).exists()
    assert len(list((repo_task / "outbox" / O.SELFTEST).glob("*.json"))) == 1
    O.ingest(repo_task)
    assert _rows(repo_task)[-1]["msg"] == "m"


# ---------------------------------------------------------------- broker / mounts
def test_broker_ingest_all_survives_errors(tmp_path, monkeypatch):
    run = tmp_path / "run"
    (run / "tasks" / "a").mkdir(parents=True)
    (run / "tasks" / "b").mkdir(parents=True)
    seen = []

    def boom(td, log=None):
        seen.append(td.name)
        if td.name == "a":
            raise RuntimeError("x")
        return 0

    monkeypatch.setattr(B.outbox, "ingest", boom)
    B.Broker(run).ingest_all()
    assert seen == ["a", "b"]
    assert "outbox ingest error" in (run / "broker.log").read_text()


def _run_with_task(tmp_path):
    run = tmp_path / "runs" / "r1"
    t = run / "tasks" / "L1__001"
    (t / "task").mkdir(parents=True)
    (t / "task" / "manifest.json").write_text("{}")
    (run / "tasks" / "not-a-task").mkdir()
    return run, t


def test_prepare_readonly_and_protected_paths(tmp_path):
    run, t = _run_with_task(tmp_path)
    C.prepare_readonly(run)
    paths = C.protected_paths(run)
    rr = run.resolve()
    tr = t.resolve()
    assert paths == [rr / "ledger", rr / "state.json",
                     tr / "ledger", tr / "queue", tr / "task"]
    assert all(p.exists() for p in paths)
    assert all((tr / "queue" / s).is_dir() for s in (q.PENDING, q.RUNNING, q.DONE))
    assert all((tr / "outbox" / k).is_dir() for k in (O.SELFTEST, O.SUBMIT, O.REPLY))
    assert json.loads((rr / "state.json").read_text()) == {}
    (rr / "state.json").write_text('{"x": 1}')
    C.prepare_readonly(run)           # idempotent, does not overwrite existing state
    assert json.loads((rr / "state.json").read_text()) == {"x": 1}


def test_build_run_argv_mounts_protected_readonly(tmp_path):
    run, _ = _run_with_task(tmp_path)
    C.prepare_readonly(run)
    argv = C.build_run_argv("n", run, lab=tmp_path, bench_repo=tmp_path / "b")
    mounts = [argv[i + 1] for i, a in enumerate(argv) if a == "--mount"]
    for p in C.protected_paths(run):
        assert f"type=bind,source={p},target={p},readonly" in mounts
    # outbox is not read-only: hiker inside the container posts into it
    assert not any("outbox" in m for m in mounts)
    assert argv.index("--mount") < argv.index(C._image())


def test_exec_container_overlays_task_readonly(tmp_path, monkeypatch):
    monkeypatch.setenv("HIKER_ROOT", str(tmp_path))
    (tmp_path / "bench_repo").mkdir()
    _, t = _run_with_task(tmp_path)
    for x in ("ledger", "queue", "outbox"):
        (t / x).mkdir()
    snap = t / "evals" / ".presnap-abc"
    (snap / "task").mkdir(parents=True)
    (snap / "task" / "manifest.json").write_text("{}")
    args = R.build_docker_cmd(["true"], gpu=0, cwd=snap, env={}, purpose=R.PURPOSE_DEV)
    mounts = [args[i + 1] for i, a in enumerate(args) if a == "--mount"]
    tr = t.resolve()
    assert mounts == [f"type=bind,source={tr / x},target={tr / x},readonly"
                      for x in R.TASK_READONLY]
    # the task directory itself stays rw (evals/ and the workspace are written)
    assert f"{tr}:{tr}" in args
    # not under a task directory: no overlays at all
    assert R.readonly_overlays(tmp_path) == []
