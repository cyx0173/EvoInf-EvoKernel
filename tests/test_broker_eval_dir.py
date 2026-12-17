"""When the same commit is submitted again, the second evaluation must not overwrite the
first one's outputs (pure path logic).

Why this file exists: a commit submitted twice in a row had both evaluations written
into `evals/<commit12>/`, and the second overwrote the first one's detail.csv /
result.json / traces*.jsonl. The first row's `detail_csv` in submissions.csv then pointed
at the second run's details, so "which shape was an evaluation slow on" silently gave
the wrong answer -- while the same code scored 9.6% apart across the two official
evaluations (0.3206 vs 0.3513), exactly when both detail files are needed most.
"""

from __future__ import annotations

from hiker.orchestrator import ledger
from hiker.submit.broker import ab_unstable, eval_out_dir

COMMIT = "195ab56ab807deadbeef"


def _finished(d):
    """Fake a "completed evaluation" -- the criterion is that result.json exists."""
    d.mkdir(parents=True, exist_ok=True)
    (d / "result.json").write_text("{}")


def test_first_eval_uses_plain_commit_dir(tmp_path):
    """In the normal case (one evaluation per commit) the directory name is unchanged,
    so old runs' paths still hold."""
    assert eval_out_dir(tmp_path, COMMIT, "t-0001-aaaa") == tmp_path / "evals" / "195ab56ab807"


def test_resubmit_same_commit_does_not_clobber(tmp_path):
    """A second evaluation of the same commit uses a ticket-suffixed directory; the first
    one's outputs stay put."""
    first = eval_out_dir(tmp_path, COMMIT, "t-0006-4273")
    _finished(first)
    second = eval_out_dir(tmp_path, COMMIT, "t-0007-ba32")
    assert second != first
    assert second.name == "195ab56ab807-t-0007-ba32"
    assert (first / "result.json").exists(), "the first evaluation's outputs must still exist"


def test_unfinished_dir_is_reused(tmp_path):
    """If the directory exists without result.json (the last evaluation crashed midway),
    it is reused, leaving no empty shells."""
    base = tmp_path / "evals" / "195ab56ab807"
    base.mkdir(parents=True)
    (base / "subset.json").write_text("{}")
    assert eval_out_dir(tmp_path, COMMIT, "t-0002-bbbb") == base


def test_empty_commit_falls_back_to_ticket(tmp_path):
    """An empty commit (rare) is named after the ticket -- tickets are unique already,
    no suffix needed."""
    d = eval_out_dir(tmp_path, "", "t-0003-cccc")
    assert d == tmp_path / "evals" / "t-0003-cccc"
    _finished(d)
    assert eval_out_dir(tmp_path, "", "t-0003-cccc") == d


# ---- ab_unstable: carry the "still unstable after abab retest" signal into the ledger ----

def test_ab_unstable_counts_workloads(tmp_path):
    """With unstable workloads, record the count rather than dumping the list into the CSV."""
    meta = {"ab": {"enabled": True, "jitter_tol": 0.15, "unstable_after_retest": [6, 12]}}
    assert ab_unstable(meta) == "2"


def test_ab_unstable_zero_means_measured_and_stable(tmp_path):
    """Measured and all stable -> "0"; must **not** share the empty string with "not measured"."""
    assert ab_unstable({"ab": {"enabled": True, "unstable_after_retest": []}}) == "0"
    assert ab_unstable({"ab": {"enabled": True}}) == "0"


def test_ab_unstable_empty_when_ab_off(tmp_path):
    """abab off / metadata missing -> empty string, meaning "this row has no such signal"."""
    assert ab_unstable({"ab": {"enabled": False, "unstable_after_retest": [1]}}) == ""
    assert ab_unstable({}) == ""
    assert ab_unstable({"ab": None}) == ""


def test_ab_unstable_is_a_ledger_column():
    """The column must really be in the header, otherwise DictWriter's
    extrasaction="ignore" silently drops it."""
    h = ledger.SUBMISSION_HEADER
    assert "ab_unstable" in h
    # new columns go at the end (old CSVs are read by name): only columns added later may
    # follow it
    assert h[h.index("ab_unstable") + 1:] == ["metric", "speedup_vs_baseline_geomean"]
