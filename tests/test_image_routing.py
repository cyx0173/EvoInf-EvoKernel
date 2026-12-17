"""Routing between the two images + eval-command detection in `hiker gpu-run` + pre-submit selftest.

Fully hermetic: docker / GPU / socket are all stubbed at the boundary; git uses a local repo
in a tmp directory.

Why pin this: scoring only trusts the eval image (CuTe DSL 4.4.2 = the official stack), and
profiling only works in the agent image (4.6.3 + IKET). A path silently landing on the other
image raises no error -- it just silently skews the scoring basis or the profiling results.
"""

from __future__ import annotations

import contextlib
import types

import pytest
from test_evaluator_helpers import E, RefRow, _bench_task, _trace

from hiker.bench.contract import EvalResult
from hiker.cli import main
from hiker.flow import vcs
from hiker.gpu_runner import client as C, daemon as D, runner as R
from hiker.orchestrator import ledger
from hiker.submit import queue as q


@pytest.fixture(autouse=True)
def _clean_image_env(monkeypatch):
    for k in ("HIKER_AGENT_IMAGE", "HIKER_EVAL_IMAGE", "HIKER_EXEC_IMAGE", "HIKER_GPU_SOCKET",
              "HIKER_GPU"):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setenv("HIKER_EXEC", "docker")


# ---------------------------------------------------------------- detection
@pytest.mark.parametrize("cmd", [
    ["sol-execbench", "prob", "--solution", "s.json"],
    ["/venv/bin/sol-execbench", "x"],
    ["bash", "-c", "sol-execbench a -o t1.jsonl; sol-execbench b -o t2.jsonl"],  # abab shape
    ["bash", "-c", "cd /x && sol-execbench a"],
    ["python", "-m", "sol_execbench", "x"],
    ["python3", "-m", "sol_execbench.cli", "x"],
    ["env", "A=1", "sol-execbench", "x"],
])
def test_looks_like_eval_positive(cmd):
    assert R.looks_like_eval(cmd)


@pytest.mark.parametrize("cmd", [
    ["python3", "bench.py"],
    ["python", "/sol-execbench/scripts/x.py"],   # reading a bench script != evaluating
    ["cat", "sol-execbench.log"],
    ["grep", "-r", "sol_execbench", "."],
    ["bash", "-c", "echo 'unbalanced"],           # a shlex failure must not blow up
    [],
])
def test_looks_like_eval_negative(cmd):
    assert not R.looks_like_eval(cmd)


def test_classify_only_upgrades_to_eval():
    ev = ["sol-execbench", "x"]
    assert R.classify(ev, R.PURPOSE_DEV) == R.PURPOSE_EVAL
    assert R.classify(["python", "k.py"], R.PURPOSE_DEV) == R.PURPOSE_DEV
    # Declared eval is always eval, whatever the command (host eval paths are never "downgraded")
    assert R.classify(["python", "k.py"], R.PURPOSE_EVAL) == R.PURPOSE_EVAL
    assert R.classify(["python", "k.py"]) == R.PURPOSE_EVAL
    # A profiler wrapping an eval command = profiling; stays on the agent image (the eval image
    # has no run-iket)
    prof = ["run-iket", "--output-dir", "o", "profile", "--", "sol-execbench", "x"]
    assert R.is_profiler(prof)
    assert R.classify(prof, R.PURPOSE_DEV) == R.PURPOSE_DEV
    assert R.classify(["/usr/local/cuda/bin/ncu", "sol-execbench", "x"], R.PURPOSE_DEV) \
        == R.PURPOSE_DEV


def test_build_docker_cmd_picks_image_by_purpose(tmp_path, monkeypatch):
    monkeypatch.setenv("HIKER_ROOT", str(tmp_path))
    (tmp_path / "bench_repo").mkdir()
    for purpose, img in ((R.PURPOSE_EVAL, R.DEFAULT_EVAL_IMAGE),
                         (R.PURPOSE_DEV, R.DEFAULT_AGENT_IMAGE)):
        args = R.build_docker_cmd(["true"], gpu=0, cwd=tmp_path, env={}, purpose=purpose)
        assert img in args and args[-1] == "true"
        other = R.DEFAULT_AGENT_IMAGE if img == R.DEFAULT_EVAL_IMAGE else R.DEFAULT_EVAL_IMAGE
        assert other not in args
    # no purpose given = eval
    assert R.build_docker_cmd(["true"], gpu=0, cwd=tmp_path, env={})[-2] == R.DEFAULT_EVAL_IMAGE


# ---------------------------------------------------------------- daemon / client
@pytest.fixture
def fake_gpu(tmp_path, monkeypatch):
    """Stub lease / snapshot / execute; return a dict recording the execute call."""
    seen = {}

    @contextlib.contextmanager
    def fake_lease(policy, **kw):
        yield 5

    def fake_execute(cmd, **kw):
        seen.update(kw, cmd=list(cmd))
        return 0, False, None

    monkeypatch.setattr(C, "lease", fake_lease)
    monkeypatch.setattr(C.gpolicy, "snapshot", lambda g: {})
    monkeypatch.setattr(R, "execute", fake_execute)
    monkeypatch.setattr(D, "_ALLOW_ROOTS", [tmp_path.resolve()])
    monkeypatch.setattr(D, "_log", lambda m: seen.setdefault("log", []).append(m))
    return seen


def test_daemon_default_purpose_is_eval(tmp_path, fake_gpu):
    r = D.handle({"cmd": ["python", "k.py"], "cwd": str(tmp_path)})
    assert r["rc"] == 0 and r["purpose"] == "eval" and r["image"] == R.DEFAULT_EVAL_IMAGE
    assert fake_gpu["purpose"] == "eval"


def test_daemon_dev_purpose_and_eval_upgrade(tmp_path, fake_gpu):
    r = D.handle({"cmd": ["python", "k.py"], "cwd": str(tmp_path), "purpose": "dev"})
    assert (r["purpose"], r["image"]) == ("dev", R.DEFAULT_AGENT_IMAGE)
    # Talking to the socket directly to bypass `hiker gpu-run`'s detection doesn't help: the
    # daemon checks again itself
    r = D.handle({"cmd": ["bash", "-c", "sol-execbench x"], "cwd": str(tmp_path),
                  "purpose": "dev"})
    assert (r["purpose"], r["image"]) == ("eval", R.DEFAULT_EVAL_IMAGE)
    assert fake_gpu["purpose"] == "eval"
    assert any("detected as an eval command" in m for m in fake_gpu["log"])


def test_daemon_rejects_unknown_purpose_and_ignores_image_field(tmp_path, fake_gpu):
    r = D.handle({"cmd": ["true"], "cwd": str(tmp_path), "purpose": "root"})
    assert r["rc"] == 2 and "purpose" in r["error"]
    # The protocol has no image field: sending one has no effect
    r = D.handle({"cmd": ["true"], "cwd": str(tmp_path), "purpose": "dev", "image": "evil:1"})
    assert r["image"] == R.DEFAULT_AGENT_IMAGE


def test_daemon_mounts_only_task_scope(tmp_path, fake_gpu):
    """The whole --allow root is no longer added to extra_mounts; an extra outside this task's
    directory is rejected outright (_Handler turns it into rc=126)."""
    td = tmp_path / "r1" / "tasks" / "t"
    (td / "task").mkdir(parents=True)
    (td / "task" / "manifest.json").write_text("{}")
    other = tmp_path / "r2" / "tasks" / "t"
    other.mkdir(parents=True)
    r = D.handle({"cmd": ["true"], "cwd": str(td), "extra_mounts": [str(td / "evals")]})
    assert r["rc"] == 0 and fake_gpu["extra_mounts"] == [(td / "evals").resolve()]
    assert tmp_path.resolve() not in fake_gpu["extra_mounts"]
    with pytest.raises(PermissionError, match="this task's directory"):
        D.handle({"cmd": ["true"], "cwd": str(td), "extra_mounts": [str(other)]})


def test_daemon_gpus_flag(monkeypatch, tmp_path):
    with pytest.raises(SystemExit):
        D.main(["--allow", str(tmp_path), "--gpus", "2-5"])
    seen = {}
    monkeypatch.setattr(D, "serve", lambda sock, allow, gpus=None: seen.update(gpus=gpus))
    assert D.main(["--allow", str(tmp_path), "--gpus", "2,3,4,5"]) == 0
    assert seen["gpus"] == "2,3,4,5"


def test_daemon_leases_within_its_gpus(tmp_path, fake_gpu, monkeypatch):
    """The daemon's range lives in process memory (_GPUS), not an env var; a client-sent
    allow_gpus field has no effect."""
    import os
    seen = {}

    @contextlib.contextmanager
    def rec_lease(policy, **kw):
        seen.update(kw)
        yield 4

    monkeypatch.setattr(C, "lease", rec_lease)
    monkeypatch.setattr(D, "_GPUS", {2, 3, 4, 5})
    r = D.handle({"cmd": ["true"], "cwd": str(tmp_path), "allow_gpus": [0, 1]})
    assert r["rc"] == 0 and seen["allow"] == {2, 3, 4, 5}
    assert "HIKER_GPUS" not in os.environ


def test_lease_forced_gpu_outside_allow(monkeypatch, tmp_path):
    monkeypatch.setenv("HIKER_GPU_LEASE_DIR", str(tmp_path))
    monkeypatch.setenv("HIKER_GPU", "7")
    with pytest.raises(ValueError, match="HIKER_GPU=7"), C.lease("LEAST_OCCUPIED", allow={2, 3}):
        pass
    monkeypatch.setenv("HIKER_GPU", "3")
    with C.lease("LEAST_OCCUPIED", allow={2, 3}) as g:
        assert g == 3


def test_local_gpu_run_passes_allow_but_socket_does_not(tmp_path, monkeypatch):
    """The host-local path (seed / broker) leases by allow_gpus; socket requests omit the field."""
    seen = {}

    @contextlib.contextmanager
    def rec_lease(policy, **kw):
        seen.update(kw)
        yield 2

    monkeypatch.setattr(C, "lease", rec_lease)
    monkeypatch.setattr(C.gpolicy, "snapshot", lambda g: {})
    monkeypatch.setattr(R, "execute", lambda cmd, **kw: (0, False, None))
    assert C.gpu_run(["true"], cwd=tmp_path, allow_gpus={2, 3}).gpu == 2
    assert seen["allow"] == {2, 3}
    sock = tmp_path / "gpu.sock"
    sock.touch()
    monkeypatch.setenv("HIKER_GPU_SOCKET", str(sock))
    sent = {}
    monkeypatch.setattr(C, "_remote_run", lambda s, req: sent.update(req) or "ok")
    C.gpu_run(["true"], cwd=tmp_path, allow_gpus={2, 3})
    assert not any("gpu" in k for k in sent)


def test_client_local_path_classifies(tmp_path, fake_gpu):
    res = C.gpu_run(["sol-execbench", "x"], cwd=tmp_path, purpose=R.PURPOSE_DEV)
    assert (res.purpose, res.image) == ("eval", R.DEFAULT_EVAL_IMAGE)
    res = C.gpu_run(["python", "k.py"], cwd=tmp_path, purpose=R.PURPOSE_DEV)
    assert (res.purpose, res.image) == ("dev", R.DEFAULT_AGENT_IMAGE)
    res = C.gpu_run(["python", "k.py"], cwd=tmp_path)
    assert res.purpose == "eval" and fake_gpu["purpose"] == "eval"


def test_client_socket_path_sends_purpose(tmp_path, monkeypatch):
    sock = tmp_path / "gpu.sock"
    sock.touch()
    monkeypatch.setenv("HIKER_GPU_SOCKET", str(sock))
    sent = {}
    monkeypatch.setattr(C, "_remote_run", lambda s, req: sent.update(req) or "ok")
    assert C.gpu_run(["true"], cwd=tmp_path, purpose=R.PURPOSE_DEV) == "ok"
    assert sent["purpose"] == "dev" and "image" not in sent


def test_evaluator_always_requests_eval(tmp_path, monkeypatch):
    """selftest / submit / seed / `hiker eval` all go through evaluate(): it must request eval."""
    import json

    td, _ = _bench_task(tmp_path)
    monkeypatch.setattr(E, "load_ref_rows",
                        lambda op: [RefRow(0, {"n": 1}, baseline_ms=2.0, sol_ms=1.0)])
    seen = {}

    def fake_gpu_run(cmd, **kw):
        seen.update(kw)
        with open(cmd[cmd.index("-o") + 1], "w") as f:
            f.write(json.dumps(_trace({"n": 1}, lat=1.5, ref=2.0)) + "\n")
        return C.GpuRunResult(rc=0, gpu=1, duration_s=1.0, purpose=kw["purpose"],
                              image=R.image(kw["purpose"]))

    monkeypatch.setattr(E.gpu, "gpu_run", fake_gpu_run)
    res = E.SolExecBenchEvaluator(repo=tmp_path).evaluate(
        td, mode=E.MODE_QUICK_HEAD, fraction=0.5, out_dir=td / "evals" / "q", gpus={2, 5})
    assert seen["purpose"] == R.PURPOSE_EVAL
    assert seen["allow_gpus"] == {2, 5}  # run.yaml gpu.gpus reaches the lease
    assert res.eval_meta["image"] == R.DEFAULT_EVAL_IMAGE


# ---------------------------------------------------------------- hiker gpu-run
def _gpu_run_args(cmd, output=None):
    return types.SimpleNamespace(cmd=cmd, timeout=10, policy="LEAST_OCCUPIED", output=output)


def test_cli_gpu_run_warns_on_eval_and_asks_dev(tmp_path, monkeypatch, capsys):
    calls = []

    def fake(cmd, **kw):
        calls.append(kw)
        return C.GpuRunResult(rc=0, gpu=0, duration_s=1.0, purpose=R.classify(cmd, kw["purpose"]),
                              image="img")

    monkeypatch.setattr(main.gpuc, "gpu_run", fake)
    out = str(tmp_path / "o.txt")
    assert main.cmd_gpu_run(_gpu_run_args(["sol-execbench", "x"], out)) == 0
    err = capsys.readouterr()
    assert ("not recommended" in err.err and "hiker selftest" in err.err
            and "purpose=eval" in err.out)
    # The client always declares dev; classify does the upgrade (single rule, on the daemon side)
    assert calls[-1]["purpose"] == R.PURPOSE_DEV

    main.cmd_gpu_run(_gpu_run_args(["python", "k.py"], out))
    err = capsys.readouterr()
    assert err.err == "" and "purpose=dev" in err.out

    main.cmd_gpu_run(_gpu_run_args(["run-iket", "profile", "--", "sol-execbench", "x"], out))
    err = capsys.readouterr().err
    assert "profiler" in err and "not recommended" not in err


def test_cli_gpu_run_usage_and_help(capsys):
    assert main.cmd_gpu_run(_gpu_run_args([])) == 2
    assert "do not put `--`" in capsys.readouterr().err
    with pytest.raises(SystemExit):
        main.build_parser().parse_args(["gpu-run", "--help"])
    h = capsys.readouterr().out
    assert "not recommended" in h and "hiker selftest" in h


# ---------------------------------------------------------------- pre-submit selftest
MAN = {"task_id": "L1/999_demo",
       "submit_policy": {"max_submissions": 3, "min_interval_seconds": 0}}


@pytest.fixture
def repo_task(task_dir):
    import json
    (task_dir / "task" / "manifest.json").write_text(json.dumps(MAN))
    vcs.init_repo(task_dir / "submit")
    (task_dir / "submit" / "kernel.py").write_text("v = 2\n")
    return task_dir


def _selftest_rows(task_dir):
    import csv
    with open(ledger.selftest_path(task_dir)) as f:
        return list(csv.DictReader(f))


def _submit_args(task_dir, **kw):
    a = {"task_dir": str(task_dir), "message": "try v2", "wait": False, "timeout": 5,
         "precheck": "quick", "precheck_timeout": 60, "policy": "LEAST_OCCUPIED", **kw}
    return types.SimpleNamespace(**a)


def _fake_evaluate(monkeypatch, *, passed, total=4, status="ok"):
    seen = []

    def fake(self, root, **kw):
        # What gets evaluated must be the commit snapshot, not the workspace
        seen.append({"root": root, "kernel": (root / "submit" / "kernel.py").read_text(), **kw})
        return EvalResult(status=status, mode=kw["mode"], n_passed=passed, n_total=total,
                          score_mean=0.4, latency_geomean_ms=1.0, speedup_vs_sol_geomean=0.2,
                          eval_meta={"image": R.DEFAULT_EVAL_IMAGE})

    monkeypatch.setattr(main.SolExecBenchEvaluator, "evaluate", fake)
    return seen


def test_submit_precheck_pass_enqueues(repo_task, monkeypatch, capsys):
    seen = _fake_evaluate(monkeypatch, passed=4)
    assert main.cmd_submit(_submit_args(repo_task)) == 0
    pend = q.list_pending(repo_task)
    assert len(pend) == 1 and pend[0]["precheck"]["n_passed"] == 4
    commit = pend[0]["commit"]
    s = seen[0]
    assert s["root"] != repo_task and ".presnap-" in s["root"].name and s["kernel"] == "v = 2\n"
    assert s["mode"] == main.MODE_QUICK_HEAD and s["ab"] is None
    assert not s["root"].exists()  # the snapshot is deleted after use
    row = _selftest_rows(repo_task)[-1]
    assert row["commit"] == commit and row["msg"] == "submit precheck: try v2"
    assert "submitted: ticket=" in capsys.readouterr().out


def test_submit_precheck_fail_does_not_enqueue(repo_task, monkeypatch, capsys):
    _fake_evaluate(monkeypatch, passed=3)
    assert main.cmd_submit(_submit_args(repo_task)) == 6
    assert q.list_pending(repo_task) == []
    err = capsys.readouterr().err
    assert "pre-submit selftest did not pass" in err and "quota not charged" in err
    # not enqueued -> no quota used
    quota, e = main._quota_check(repo_task, MAN)
    assert e is None and quota == (0, 3)


def test_submit_precheck_eval_error_rejected(repo_task, monkeypatch):
    _fake_evaluate(monkeypatch, passed=0, total=0, status="error")
    assert main.cmd_submit(_submit_args(repo_task)) == 6


def test_submit_precheck_full_mode(repo_task, monkeypatch):
    seen = _fake_evaluate(monkeypatch, passed=4)
    assert main.cmd_submit(_submit_args(repo_task, precheck="full")) == 0
    assert seen[0]["mode"] == main.MODE_FULL and seen[0]["fraction"] == 1.0


def test_submit_quota_checked_before_gpu(repo_task, monkeypatch):
    """With the quota exhausted, no GPU should be wasted on the pre-submit selftest."""
    for i in range(3):
        q.enqueue(repo_task, {"commit": f"c{i}"})
    seen = _fake_evaluate(monkeypatch, passed=4)
    assert main.cmd_submit(_submit_args(repo_task)) == 4
    assert seen == []


def test_submit_quota_rechecked_after_precheck(repo_task, monkeypatch):
    """Quota used up by another agent on the same task during the precheck -> rejected again
    before enqueueing."""
    def fake(self, root, **kw):
        for i in range(3):
            q.enqueue(repo_task, {"commit": f"other{i}"})
        return EvalResult(status="ok", mode=kw["mode"], n_passed=1, n_total=1, score_mean=0.5,
                          latency_geomean_ms=1.0, speedup_vs_sol_geomean=0.2)

    monkeypatch.setattr(main.SolExecBenchEvaluator, "evaluate", fake)
    assert main.cmd_submit(_submit_args(repo_task)) == 4
    assert len(q.list_pending(repo_task)) == 3


def test_submit_snapshot_failure_rejected(repo_task, monkeypatch):
    monkeypatch.setattr(main, "checkout_snapshot", lambda td, c, name=None: td)
    seen = _fake_evaluate(monkeypatch, passed=4)
    assert main.cmd_submit(_submit_args(repo_task)) == 6
    assert seen == [] and q.list_pending(repo_task) == []


def test_selftest_cli_still_records_dirty_workspace(repo_task, monkeypatch):
    """`hiker selftest` semantics are unchanged after the refactor: dirty workspace -> empty
    commit column, and the workspace itself is evaluated."""
    seen = _fake_evaluate(monkeypatch, passed=4)
    a = types.SimpleNamespace(task_dir=str(repo_task), full=False, random=None, fraction=0.25,
                              seed=None, abab=False, jitter_tol=0.15, max_retest=2,
                              policy="LEAST_OCCUPIED", timeout=60, msg="m", json=False)
    assert main.cmd_selftest(a) == 0
    assert seen[0]["root"] == repo_task
    rows = _selftest_rows(repo_task)
    assert rows[-1]["commit"] == "" and rows[-1]["msg"] == "m"
