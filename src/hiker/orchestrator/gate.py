"""Acceptance gate (DESIGN §4.4).

Input is the task's **official score sequence** from submissions.csv + flow_result.json,
**independent of any file hash** -- the previous system judged "did the agent do work"
by the md5 of kernel.py, and all three misjudgments it allows (burning budget for
nothing / sealing a regressed solution / sealing a failing solution) actually happened
(DESIGN §1.1).
"""

from __future__ import annotations

import dataclasses
import pathlib
from typing import Any, Dict, Optional

from . import ledger

ACCEPTED = "ACCEPTED"
ACCEPTED_CONVERGED = "ACCEPTED_CONVERGED"
RETRY = "RETRY"
REGRESSED = "REGRESSED"
EVAL_FAILED = "EVAL_FAILED"
BLOCKED = "BLOCKED"
DEAD = "DEAD"

TERMINAL = {ACCEPTED, ACCEPTED_CONVERGED, REGRESSED, BLOCKED}


@dataclasses.dataclass
class Decision:
    verdict: str
    reason: str
    best_score: Optional[float] = None
    best_commit: Optional[str] = None
    rollback_to: Optional[str] = None
    dead: bool = False

    @property
    def terminal(self) -> bool:
        return self.verdict in TERMINAL


def decide(
    task_dir: pathlib.Path,
    flow_result: Dict[str, Any],
    *,
    eps: float = 0.005,
    baseline_score: Optional[float] = None,
    eval_retries_exhausted: bool = False,
) -> Decision:
    """baseline_score = the task's historical best before this attempt started
    (None = no successful submission yet)."""
    task_dir = pathlib.Path(task_dir)
    rows = ledger.submissions(task_dir)
    exit_reason = (flow_result or {}).get("exit_reason") or "unknown"
    best = ledger.best_row(task_dir)

    if best is None:
        # Not a single successful official evaluation
        if rows and eval_retries_exhausted:
            return Decision(BLOCKED, "official evaluation failed for every submission; "
                                     "retries exhausted", dead=False)
        if rows:
            return Decision(EVAL_FAILED, "submissions exist but every official evaluation "
                                         "failed; awaiting retry", dead=False)
        return Decision(
            DEAD,
            f"no submission in this attempt (flow exit_reason={exit_reason})",
            dead=True,
        )

    best_score = float(best["score_mean"])
    ctx = {"best_score": best_score, "best_commit": best.get("commit")}

    if baseline_score is None:
        return Decision(ACCEPTED, f"first official score {best_score:.4f}", **ctx)

    delta = best_score - baseline_score
    if delta > eps:
        return Decision(ACCEPTED, f"score improved {baseline_score:.4f} -> {best_score:.4f}", **ctx)
    if delta < -eps:
        return Decision(
            REGRESSED,
            f"score regressed {baseline_score:.4f} -> {best_score:.4f}; "
            f"rolling back to historical best",
            rollback_to=best.get("commit"),
            **ctx,
        )
    if exit_reason == "converged":
        return Decision(
            ACCEPTED_CONVERGED,
            f"flow declared convergence, score flat at {best_score:.4f}; sealed, will not rerun",
            **ctx,
        )
    return Decision(RETRY, f"score flat at {best_score:.4f} and budget exhausted; "
                           f"kept for a later attempt", **ctx)
