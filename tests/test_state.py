from __future__ import annotations

from hiker.orchestrator.state import RunState


def test_defaults(tmp_path):
    st = RunState(tmp_path)
    d = st.read()
    assert d["run_id"] == tmp_path.name
    assert d["dead_streak"] == 0
    assert d["aborted"] is False
    assert d["tasks"] == {}


def test_set_and_get_task(tmp_path):
    st = RunState(tmp_path)
    st.set_task("L1/1", verdict="ACCEPTED", score=0.5)
    assert st.task("L1/1")["verdict"] == "ACCEPTED"
    assert st.path.exists()


def test_bump_attempt(tmp_path):
    st = RunState(tmp_path)
    assert st.bump_attempt("L1/1") == 1
    assert st.bump_attempt("L1/1") == 2
    assert st.task("L1/1")["attempts"] == 2


def test_dead_streak_increments_and_aborts(tmp_path):
    st = RunState(tmp_path)
    st.record_verdict("L1/1", "DEAD", dead=True, max_dead=3)
    st.record_verdict("L1/2", "DEAD", dead=True, max_dead=3)
    assert not st.aborted
    out = st.record_verdict("L1/3", "DEAD", dead=True, max_dead=3)
    assert out["dead_streak"] == 3
    assert st.aborted
    assert "zero output" in st.abort_reason()


def test_dead_streak_resets_on_success(tmp_path):
    st = RunState(tmp_path)
    st.record_verdict("L1/1", "DEAD", dead=True, max_dead=3)
    st.record_verdict("L1/2", "ACCEPTED", dead=False, max_dead=3)
    assert st.read()["dead_streak"] == 0
    assert not st.aborted


def test_max_dead_zero_never_aborts(tmp_path):
    st = RunState(tmp_path)
    for i in range(5):
        st.record_verdict(f"L1/{i}", "DEAD", dead=True, max_dead=0)
    assert not st.aborted
