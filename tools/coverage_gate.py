#!/usr/bin/env python3
"""Coverage gate: both modes run the same pytest+coverage; they differ only in what
happens when the threshold is not met.

- `--mode warn`    (commit stage): soft warning. Below threshold it only prints a warning
  and **exits 0**, so the commit goes through.
- `--mode enforce` (push stage): hard reject. Below threshold it **exits 1** and blocks the push.

Design trade-off: both modes run the same command, so "the number you see at commit time ==
the number that blocks you at push time"; there are never two conflicting measurements.
Any error (pytest crashes, the number cannot be parsed) is **fail-closed** in enforce mode
(treated as below threshold) and only warns in warn mode -- the gate prefers false rejects
over false accepts.

Threshold source: [tool.coverage.report] fail_under in pyproject.toml (single source of
truth, read through coverage's own config API, so it is the same value `pytest --cov`
uses); the command-line --min is used only when it is not set (reads as 0). The omit list
also lives there; this script does not duplicate it.
"""
from __future__ import annotations

import argparse
import subprocess
import sys


def _measure() -> float:
    """Run the tests and return the total coverage percentage (float). Exceptions propagate;
    the caller handles them according to the mode."""
    # --cov-report= silences the terminal report; the total comes from `coverage report`.
    # --cov-fail-under=0 keeps pytest itself from ever failing on coverage; this script decides.
    subprocess.run(
        [sys.executable, "-m", "pytest", "-q", "--cov=hiker",
         "--cov-report=", "--cov-fail-under=0"],
        check=True,
    )
    out = subprocess.run(
        [sys.executable, "-m", "coverage", "report", "--format=total"],
        check=True, capture_output=True, text=True,
    ).stdout.strip()
    return float(out)


def _threshold(fallback: float) -> float:
    """Gate threshold: pyproject's fail_under; falls back to ``fallback`` only when unset
    (coverage reads it as 0)."""
    # Lazy import: if coverage is missing, the error lands in main's try, so warn mode still
    # only warns and does not block the commit
    import coverage

    v = float(coverage.Coverage().get_option("report:fail_under") or 0.0)
    return v if v > 0 else fallback


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Coverage gate (warn = soft / enforce = hard)")
    ap.add_argument("--mode", choices=["warn", "enforce"], default="warn")
    ap.add_argument("--min", type=float, default=85.0,
                    help="fallback threshold, used only when pyproject has no "
                         "[tool.coverage.report] fail_under")
    a = ap.parse_args(argv)

    try:
        gate = _threshold(a.min)
        pct = _measure()
    except Exception as e:
        msg = f"coverage gate failed to run: {e}"
        if a.mode == "enforce":
            print(f"❌ {msg} -- push stage treats this as below threshold (fail-closed).",
                  file=sys.stderr)
            return 1
        print(f"⚠️  {msg} -- commit stage only warns; please fix soon.", file=sys.stderr)
        return 0

    if pct >= gate:
        print(f"✅ coverage {pct:.2f}% >= {gate:g}%.")
        return 0

    if a.mode == "enforce":
        print(f"❌ coverage {pct:.2f}% < {gate:g}% -- push rejected. "
              f"Add tests or adjust the omit list (with a rationale in pyproject), then retry.",
              file=sys.stderr)
        return 1
    print(f"⚠️  coverage {pct:.2f}% < {gate:g}% -- commit allowed, but push will be rejected. "
          f"Please close the gap before pushing.", file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
