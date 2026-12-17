"""tools/coverage_gate.py takes its threshold from pyproject's fail_under.

Previously the script only honored `--min` (default 85) while its docstring claimed
"pyproject's fail_under is authoritative": changing pyproject moved `pytest --cov` but
left both pre-commit stages gating on the old number. It now reads the value through
coverage's own config API and falls back to `--min` only when unset (reads as 0).

Hermetic: cwd is switched to a tmp dir (coverage only looks for config files in cwd),
and `_measure` is stubbed so pytest is never actually run.
"""

from __future__ import annotations

import importlib.util
import pathlib

import pytest

_PATH = pathlib.Path(__file__).resolve().parents[1] / "tools" / "coverage_gate.py"
_spec = importlib.util.spec_from_file_location("coverage_gate", _PATH)
G = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(G)


@pytest.fixture
def cfg_dir(tmp_path, monkeypatch):
    """cwd = an empty tmp dir; returns a function that writes pyproject.toml."""
    monkeypatch.delenv("COVERAGE_RCFILE", raising=False)
    monkeypatch.chdir(tmp_path)

    def write(body: str) -> None:
        (tmp_path / "pyproject.toml").write_text(body)
    return write


def test_threshold_reads_pyproject_fail_under(cfg_dir):
    cfg_dir("[tool.coverage.report]\nfail_under = 91.5\n")
    assert G._threshold(85.0) == 91.5


def test_threshold_falls_back_to_min_when_unset(cfg_dir):
    cfg_dir("[tool.coverage.report]\nshow_missing = true\n")
    assert G._threshold(77.0) == 77.0


def test_main_gates_on_pyproject_not_min(cfg_dir, monkeypatch, capsys):
    cfg_dir("[tool.coverage.report]\nfail_under = 90\n")
    monkeypatch.setattr(G, "_measure", lambda: 88.0)
    # --min 50 must not let it pass: the threshold is pyproject's 90
    assert G.main(["--mode", "enforce", "--min", "50"]) == 1
    assert "< 90%" in capsys.readouterr().err
    assert G.main(["--mode", "warn", "--min", "50"]) == 0
    monkeypatch.setattr(G, "_measure", lambda: 92.0)
    assert G.main(["--mode", "enforce"]) == 0
    assert ">= 90%" in capsys.readouterr().out


def test_unreadable_threshold_fails_closed_only_on_enforce(cfg_dir, monkeypatch):
    def boom(_fallback):
        raise RuntimeError("broken config")
    monkeypatch.setattr(G, "_threshold", boom)
    monkeypatch.setattr(G, "_measure", lambda: 99.0)
    assert G.main(["--mode", "enforce"]) == 1
    assert G.main(["--mode", "warn"]) == 0
