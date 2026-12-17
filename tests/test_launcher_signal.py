"""Launcher signal cleanup (hermetic: no docker / no real signals / no processes).

Guards against a past incident: after `kill <launcher pid>` the container was orphaned and
the agents inside kept burning tokens -- because SIGTERM terminates the process by default
and `finally` never runs.
"""

from __future__ import annotations

import pytest

from hiker.orchestrator import launcher as L


class _FakeContainer:
    def __init__(self, boom=False):
        self.destroyed = 0
        self.boom = boom

    def destroy(self):
        self.destroyed += 1
        if self.boom:
            raise RuntimeError("docker is down")


class _FakeBroker:
    def __init__(self):
        self.stopped = 0

    def stop(self):
        self.stopped += 1


def _launcher(tmp_path, *, container=None, broker=None):
    """Bypass __init__ (it reads run.yaml / builds a provider); set only what cleanup needs."""
    lc = L.Launcher.__new__(L.Launcher)
    lc.run_dir = tmp_path
    lc.container = container
    lc.broker = broker
    lc._stopping = False
    return lc


def test_emergency_cleanup_destroys_container_and_stops_broker(tmp_path, monkeypatch):
    monkeypatch.setattr(L.ledger, "merge_run_ledger", lambda run_dir: [])
    c, b = _FakeContainer(), _FakeBroker()
    lc = _launcher(tmp_path, container=c, broker=b)
    lc.emergency_cleanup("signal SIGTERM")
    assert (c.destroyed, b.stopped) == (1, 1)
    assert "cleanup" in (tmp_path / "launcher.log").read_text()


def test_emergency_cleanup_runs_once(tmp_path, monkeypatch):
    monkeypatch.setattr(L.ledger, "merge_run_ledger", lambda run_dir: [])
    c, b = _FakeContainer(), _FakeBroker()
    lc = _launcher(tmp_path, container=c, broker=b)
    lc.emergency_cleanup("signal SIGTERM")
    lc.emergency_cleanup("signal SIGINT")
    assert (c.destroyed, b.stopped) == (1, 1)


def test_emergency_cleanup_still_stops_broker_when_destroy_raises(tmp_path, monkeypatch):
    """Even if destroying the container fails, the broker must still be stopped and
    "clean up by hand" logged."""
    monkeypatch.setattr(L.ledger, "merge_run_ledger", lambda run_dir: [])
    c, b = _FakeContainer(boom=True), _FakeBroker()
    lc = _launcher(tmp_path, container=c, broker=b)
    lc.emergency_cleanup("signal SIGTERM")
    assert b.stopped == 1
    assert "docker rm -f" in (tmp_path / "launcher.log").read_text()


def test_emergency_cleanup_tolerates_missing_parts(tmp_path, monkeypatch):
    def _boom(run_dir):
        raise OSError("ledger not writable")

    monkeypatch.setattr(L.ledger, "merge_run_ledger", _boom)
    lc = _launcher(tmp_path)          # neither container nor broker exists yet
    lc.emergency_cleanup("signal SIGINT")   # must not raise


def test_signal_handler_cleans_up_then_hard_exits(tmp_path, monkeypatch):
    """The installed handler: clean up first, then os._exit(130) -- never wait for workers."""
    monkeypatch.setattr(L.ledger, "merge_run_ledger", lambda run_dir: [])
    c, b = _FakeContainer(), _FakeBroker()
    lc = _launcher(tmp_path, container=c, broker=b)

    installed = {}
    monkeypatch.setattr(L.signal, "signal", lambda sig, fn: installed.setdefault(sig, fn))
    exited = []
    monkeypatch.setattr(L.os, "_exit", lambda code: exited.append(code))

    lc._install_signal_handlers()
    assert L.signal.SIGTERM in installed and L.signal.SIGINT in installed

    installed[L.signal.SIGTERM](int(L.signal.SIGTERM), None)
    assert (c.destroyed, b.stopped) == (1, 1)
    assert exited == [130]


def test_install_signal_handlers_survives_non_main_thread(tmp_path, monkeypatch):
    """Failing to install signals off the main thread is normal (embedded use) and must not
    crash the run."""
    def _raise(sig, fn):
        raise ValueError("signal only works in main thread")

    monkeypatch.setattr(L.signal, "signal", _raise)
    lc = _launcher(tmp_path)
    lc._install_signal_handlers()


def test_ledger_merge_failure_does_not_block_cleanup(tmp_path, monkeypatch):
    monkeypatch.setattr(L.ledger, "merge_run_ledger",
                        lambda run_dir: (_ for _ in ()).throw(RuntimeError("x")))
    c = _FakeContainer()
    lc = _launcher(tmp_path, container=c)
    lc.emergency_cleanup("signal SIGTERM")
    assert c.destroyed == 1


if __name__ == "__main__":       # pragma: no cover
    raise SystemExit(pytest.main([__file__]))
