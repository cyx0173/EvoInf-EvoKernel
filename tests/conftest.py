"""Shared fixtures: all hermetic -- only tmp_path, monkeypatch and local git; never touch
docker / GPU / network, so they are fully isolated from running experiments."""
from __future__ import annotations

import pathlib

import pytest

from hiker.orchestrator import ledger


@pytest.fixture
def task_dir(tmp_path: pathlib.Path) -> pathlib.Path:
    d = tmp_path / "task-work"
    for sub in ("task", "submit", "state", "ledger", "logs",
                "queue/pending", "queue/running", "queue/done"):
        (d / sub).mkdir(parents=True, exist_ok=True)
    (d / "task" / "manifest.json").write_text('{"task_id": "L1/999_demo"}')
    (d / "task" / "SPEC.md").write_text("# demo spec\n")
    return d


def add_submission(task_dir: pathlib.Path, **row) -> None:
    """Append one row to submissions.csv (with the ledger's is_best recomputation)."""
    base = {
        "seq": 0, "ticket": "t-0000", "agent": "large_model", "commit": "abc123",
        "eval_status": "ok", "score_mean": 0.5, "n_passed": 4, "n_total": 4,
        "task_id": "L1/999_demo",
    }
    base.update(row)
    ledger.append_submission(task_dir, base)


@pytest.fixture(autouse=True)
def _pin_accel_backend(monkeypatch):
    """Pin the accelerator backend so no test ever probes the host's vendor CLIs
    (``accel.detect()`` would otherwise run nvidia-smi / npu-smi / ...)."""
    from hiker.gpu_runner import accel
    monkeypatch.setenv(accel.ACCEL_ENV, "nvidia")
    accel.reset_cache()
    yield
    accel.reset_cache()
