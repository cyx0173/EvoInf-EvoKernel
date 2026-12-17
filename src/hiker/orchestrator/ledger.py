"""The three ledgers (DESIGN §7).

Single writer per file: task-level CSVs are written only by that task's CLI/broker; the
run-level view is merged idempotently by the orchestrator. Every append happens inside a
util.file_lock critical section, so concurrent writers never interleave.

`is_best` is a **derived column**: recomputed in the same critical section after every
append, guaranteeing exactly one true row per table. Rows themselves are never rewritten;
only this column is refreshed.
"""

from __future__ import annotations

import csv
import pathlib
from typing import Any, Dict, List, Optional

from .. import util

SELFTEST_HEADER = [
    "ts_utc", "task_id", "agent", "commit", "commit_ts", "msg", "mode",
    "n_workloads", "n_passed", "n_total", "score_mean", "latency_geomean_ms",
    "speedup_vs_sol_geomean", "gpu", "duration_s", "status", "seed", "detail_csv",
    # what score_mean averages: sol_score (SOL-ExecBench / custom ops with sol_ms) or
    # speedup (custom ops without SOL times); appended at the end like ab_unstable below
    "metric", "speedup_vs_baseline_geomean",
]

SUBMISSION_HEADER = [
    "seq", "ticket", "agent", "commit", "commit_ts", "ts_submit", "ts_eval_start",
    "ts_eval_end", "task_id", "msg", "n_passed", "n_total", "score_mean",
    "latency_geomean_ms", "speedup_vs_sol_geomean", "eval_status", "gpu",
    "verdict", "is_best", "detail_csv", "trace_path",
    # Number of workloads in this official evaluation that were **still unstable after the
    # A/B/A/B retest** (empty when abab is off).
    # Why: one commit submitted twice scored 20/20 ok both times, yet 0.3176 vs 0.2368 --
    # **a 34% gap**. eval_meta said `unstable_after_retest: [6, 12]`, `mem_used_mb: 63427`:
    # the GPU was contended and two abab retest rounds still did not stabilize, yet the
    # score went into the ledger and took part in `best_row()`'s max anyway.
    # In other words a "jitter-inflated high score" becomes the run's BEST **permanently**.
    # The abab verdict used to live only in `evals/<commit>/result.json`, which nobody
    # reads one by one during a post-mortem; putting it in the ledger makes it visible.
    # **New columns are always appended at the end**: existing rows are read by name
    # (DictReader); old runs' CSVs lack the column and read back None, and
    # `_refresh_is_best` fills it with an empty string on rewrite.
    "ab_unstable",
    # What score_mean averages: "sol_score" (0.5 = on par with baseline) or "speedup"
    # (custom ops without SOL times; 1.0 = on par). Never compare scores across metrics.
    "metric", "speedup_vs_baseline_geomean",
]


def selftest_path(task_dir: pathlib.Path) -> pathlib.Path:
    return pathlib.Path(task_dir) / "ledger" / "selftest.csv"


def submissions_path(task_dir: pathlib.Path) -> pathlib.Path:
    return pathlib.Path(task_dir) / "ledger" / "submissions.csv"


def append_selftest(task_dir: pathlib.Path, row: Dict[str, Any]) -> None:
    util.append_csv(selftest_path(task_dir), SELFTEST_HEADER, row)


def submissions(task_dir: pathlib.Path) -> List[Dict[str, str]]:
    return util.read_csv(submissions_path(task_dir))


def _score(row: Dict[str, str]) -> Optional[float]:
    """Only scores from successful evaluations take part in the best comparison;
    failed rows do not count."""
    if row.get("eval_status") not in ("ok", "partial_fail"):
        return None
    try:
        return float(row["score_mean"])
    except (KeyError, TypeError, ValueError):
        return None


def best_row(task_dir: pathlib.Path) -> Optional[Dict[str, str]]:
    rows = [(s, r) for r in submissions(task_dir) if (s := _score(r)) is not None]
    if not rows:
        return None
    return max(rows, key=lambda sr: (sr[0], int(sr[1].get("seq") or 0)))[1]


def best_score(task_dir: pathlib.Path) -> Optional[float]:
    r = best_row(task_dir)
    return _score(r) if r else None


def _refresh_is_best(path: pathlib.Path) -> None:
    rows = util.read_csv(path)
    if not rows:
        return
    scored = [(i, s) for i, r in enumerate(rows) if (s := _score(r)) is not None]
    winner = max(scored, key=lambda p: (p[1], p[0]))[0] if scored else None
    for i, r in enumerate(rows):
        r["is_best"] = "true" if i == winner else "false"
    with open(path, "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=SUBMISSION_HEADER, extrasaction="ignore")
        w.writeheader()
        w.writerows(rows)


def append_submission(task_dir: pathlib.Path, row: Dict[str, Any]) -> None:
    path = submissions_path(task_dir)
    with util.file_lock(path):
        path.parent.mkdir(parents=True, exist_ok=True)
        new = not path.exists() or path.stat().st_size == 0
        with open(path, "a", newline="") as f:
            w = csv.DictWriter(f, fieldnames=SUBMISSION_HEADER, extrasaction="ignore")
            if new:
                w.writeheader()
            w.writerow({k: ("" if row.get(k) is None else row.get(k)) for k in SUBMISSION_HEADER})
        _refresh_is_best(path)


def next_seq(task_dir: pathlib.Path) -> int:
    rows = submissions(task_dir)
    return max((int(r.get("seq") or 0) for r in rows), default=-1) + 1


def merge_run_ledger(run_dir: pathlib.Path) -> List[Dict[str, Any]]:
    """Idempotently merge every task ledger into the run-level view + summary."""
    run_dir = pathlib.Path(run_dir)
    tasks = sorted((run_dir / "tasks").glob("*")) if (run_dir / "tasks").is_dir() else []
    for name, header, getter in (
        ("selftest.csv", SELFTEST_HEADER, lambda d: util.read_csv(selftest_path(d))),
        ("submissions.csv", SUBMISSION_HEADER, submissions),
    ):
        rows: List[Dict[str, Any]] = []
        for t in tasks:
            rows.extend(getter(t))
        util.write_csv(run_dir / "ledger" / name, header, rows)

    summary = []
    for t in tasks:
        meta = util.read_json(t / "meta.json", {}) or {}
        b = best_row(t)
        summary.append(
            {
                "task_id": meta.get("task_id", t.name),
                "verdict": meta.get("verdict", ""),
                "attempts": meta.get("attempts", 0),
                "submissions": len(submissions(t)),
                "n_passed": (b or {}).get("n_passed", ""),
                "n_total": (b or {}).get("n_total", ""),
                "score_mean": (b or {}).get("score_mean", ""),
                "latency_geomean_ms": (b or {}).get("latency_geomean_ms", ""),
                "speedup_vs_sol_geomean": (b or {}).get("speedup_vs_sol_geomean", ""),
                "best_commit": (b or {}).get("commit", ""),
                "exit_reason": meta.get("exit_reason", ""),
                "wall_secs": meta.get("wall_secs", ""),
            }
        )
    header = list(summary[0].keys()) if summary else ["task_id"]
    util.write_csv(run_dir / "summary.tsv", header, summary)
    return summary
