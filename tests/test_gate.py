from __future__ import annotations

from conftest import add_submission

from hiker.orchestrator import gate


def test_dead_when_no_submissions(task_dir):
    d = gate.decide(task_dir, {"exit_reason": "budget_exhausted"})
    assert d.verdict == gate.DEAD
    assert d.dead is True
    assert not d.terminal  # DEAD is not in TERMINAL


def test_eval_failed_when_rows_but_no_success(task_dir):
    add_submission(task_dir, eval_status="error", score_mean="")
    d = gate.decide(task_dir, {}, eval_retries_exhausted=False)
    assert d.verdict == gate.EVAL_FAILED


def test_blocked_when_retries_exhausted(task_dir):
    add_submission(task_dir, eval_status="error", score_mean="")
    d = gate.decide(task_dir, {}, eval_retries_exhausted=True)
    assert d.verdict == gate.BLOCKED
    assert d.terminal


def test_accepted_first_score(task_dir):
    add_submission(task_dir, eval_status="ok", score_mean=0.42, commit="c1")
    d = gate.decide(task_dir, {}, baseline_score=None)
    assert d.verdict == gate.ACCEPTED
    assert d.best_score == 0.42
    assert d.best_commit == "c1"


def test_accepted_on_improvement(task_dir):
    add_submission(task_dir, eval_status="ok", score_mean=0.60)
    d = gate.decide(task_dir, {}, baseline_score=0.50, eps=0.005)
    assert d.verdict == gate.ACCEPTED


def test_regressed_rolls_back(task_dir):
    add_submission(task_dir, eval_status="ok", score_mean=0.40, commit="best9")
    d = gate.decide(task_dir, {}, baseline_score=0.50)
    assert d.verdict == gate.REGRESSED
    assert d.rollback_to == "best9"
    assert d.terminal


def test_converged_when_flat_and_declared(task_dir):
    add_submission(task_dir, eval_status="ok", score_mean=0.50)
    d = gate.decide(task_dir, {"exit_reason": "converged"}, baseline_score=0.50)
    assert d.verdict == gate.ACCEPTED_CONVERGED
    assert d.terminal


def test_retry_when_flat_not_converged(task_dir):
    add_submission(task_dir, eval_status="ok", score_mean=0.50)
    d = gate.decide(task_dir, {"exit_reason": "budget_exhausted"}, baseline_score=0.50)
    assert d.verdict == gate.RETRY
    assert not d.terminal
