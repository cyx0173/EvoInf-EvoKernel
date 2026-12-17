"""When the docker CLI hangs, `_run_docker` must return an error tuple, not raise.

Pure logic; never touches docker.

Why this file exists: under heavy machine load (many concurrent runs + a nearly full root
partition) a ticket hit `docker start` hanging for the full 60s -> `TimeoutExpired`; then the
`docker rm -f` in `finally` **also** timed out and raised a second exception that masked the
first. The whole chain bubbled up to `broker._handle` and the ticket was marked
`status=error`: charged against the quota, official score lost.

Slow docker is not an evaluation failure, and the cleanup path must never swallow the
original error. The four invariants below pin that down.
"""

from __future__ import annotations

import subprocess

import pytest

from hiker.gpu_runner import runner as R


def _fake_run(behaviour):
    """Build a fake subprocess.run: behaviour maps docker subcommands to results or exceptions."""
    calls = []

    def run(cmd, **kw):
        sub = cmd[1]                      # cmd = ["docker", <subcommand>, ...]
        calls.append(sub)
        out = behaviour.get(sub, subprocess.CompletedProcess(cmd, 0, "0\n", ""))
        if isinstance(out, BaseException):
            raise out
        return out

    return run, calls


@pytest.fixture()
def no_build(monkeypatch, tmp_path):
    """Skip the real mount/image computation: this file is about error handling, not docker args."""
    monkeypatch.setattr(R, "build_docker_cmd", lambda *a, **k: ["image", "cmd"])
    return tmp_path


def _execute(monkeypatch, behaviour, no_build, timeout=5):
    run, calls = _fake_run(behaviour)
    monkeypatch.setattr(R.subprocess, "run", run)
    res = R._run_docker(["true"], gpu=0, cwd=no_build, env={}, timeout=timeout,
                        stdout_path=None, extra_mounts=())
    return res, calls


def test_start_stuck_returns_tuple_not_exception(monkeypatch, no_build):
    """`docker start` hangs -> return (127, False, message) instead of raising."""
    (rc, timed_out, err), calls = _execute(monkeypatch, {
        "start": subprocess.TimeoutExpired(["docker", "start"], 60),
    }, no_build)
    assert rc == 127 and timed_out is False
    assert "stuck" in err
    assert "rm" in calls, "cleanup must run even when stuck"


def test_cleanup_stuck_does_not_mask_result(monkeypatch, no_build):
    """A hanging `docker rm -f` in `finally` must not affect the already-computed return value.

    This was the direct cause of the incident: the second exception masked the first, the
    broker only saw a TimeoutExpired bubbling up, and the whole ticket was marked error.
    """
    (rc, timed_out, err), _ = _execute(monkeypatch, {
        "wait": subprocess.CompletedProcess(["docker"], 0, "3\n", ""),
        "rm": subprocess.TimeoutExpired(["docker", "rm"], 60),
    }, no_build)
    assert (rc, timed_out, err) == (3, False, None), "container's own exit code must pass through"


def test_wait_timeout_still_means_command_timeout(monkeypatch, no_build):
    """`docker wait` hitting the timeout is still a **command timeout**: rc=124 + timed_out=True.

    Now that `_docker` never raises, this is the semantics most easily broken by accident
    (a timeout would degrade to rc=1).
    """
    (rc, timed_out, err), calls = _execute(monkeypatch, {
        "wait": subprocess.TimeoutExpired(["docker", "wait"], 5),
    }, no_build)
    assert rc == 124 and timed_out is True and "timed out" in err
    # stop (TERM -> grace -> KILL), not kill: let the entrypoint clean up (unlock clocks /
    # chown back to the host user)
    assert "stop" in calls and "rm" in calls


def test_docker_missing_is_not_fatal(monkeypatch, no_build):
    """A missing docker CLI (OSError) also becomes a return value -- the daemon must not crash."""
    (rc, timed_out, err), _ = _execute(monkeypatch, {
        "create": OSError("no such file: docker"),
    }, no_build)
    assert rc == 127 and timed_out is False and "docker create" in err
