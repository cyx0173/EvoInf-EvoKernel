from __future__ import annotations

from conftest import add_submission

from hiker.orchestrator import ledger


def test_append_writes_header_and_is_best(task_dir):
    add_submission(task_dir, seq=0, score_mean=0.3, commit="a")
    add_submission(task_dir, seq=1, score_mean=0.7, commit="b")
    rows = ledger.submissions(task_dir)
    assert len(rows) == 2
    best = [r for r in rows if r["is_best"] == "true"]
    assert len(best) == 1 and best[0]["commit"] == "b"


def test_best_row_prefers_higher_score_then_seq(task_dir):
    add_submission(task_dir, seq=0, score_mean=0.7, commit="a")
    add_submission(task_dir, seq=1, score_mean=0.7, commit="b")  # tie -> take the larger seq
    assert ledger.best_row(task_dir)["commit"] == "b"
    assert ledger.best_score(task_dir) == 0.7


def test_failed_eval_not_counted_as_best(task_dir):
    add_submission(task_dir, seq=0, score_mean=0.9, eval_status="error")
    add_submission(task_dir, seq=1, score_mean=0.2, eval_status="ok", commit="ok1")
    assert ledger.best_row(task_dir)["commit"] == "ok1"


def test_partial_fail_counts(task_dir):
    add_submission(task_dir, seq=0, score_mean=0.4, eval_status="partial_fail", commit="pf")
    assert ledger.best_score(task_dir) == 0.4


def test_best_row_none_when_empty(task_dir):
    assert ledger.best_row(task_dir) is None
    assert ledger.best_score(task_dir) is None


def test_next_seq(task_dir):
    assert ledger.next_seq(task_dir) == 0
    add_submission(task_dir, seq=0)
    add_submission(task_dir, seq=3)
    assert ledger.next_seq(task_dir) == 4


def test_append_selftest(task_dir):
    ledger.append_selftest(task_dir, {"task_id": "L1/999_demo", "score_mean": 0.1})
    assert ledger.selftest_path(task_dir).exists()
    assert len(__import__("hiker.util", fromlist=["read_csv"]).read_csv(
        ledger.selftest_path(task_dir))) == 1


def test_merge_run_ledger(tmp_path):
    run = tmp_path / "run"
    t = run / "tasks" / "L1__999_demo"
    (t / "ledger").mkdir(parents=True)
    from hiker import util
    util.write_json(t / "meta.json", {"task_id": "L1/999_demo", "verdict": "ACCEPTED",
                                      "attempts": 2, "exit_reason": "converged"})
    add_submission(t, seq=0, score_mean=0.55, commit="win", n_passed=4, n_total=4)
    summary = ledger.merge_run_ledger(run)
    assert (run / "summary.tsv").exists()
    assert (run / "ledger" / "submissions.csv").exists()
    assert summary[0]["verdict"] == "ACCEPTED"
    assert summary[0]["best_commit"] == "win"
    assert summary[0]["submissions"] == 1
