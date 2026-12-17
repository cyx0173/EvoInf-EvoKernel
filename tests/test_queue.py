from __future__ import annotations

from hiker.submit import queue as q


def test_enqueue_and_find(task_dir):
    ticket = q.enqueue(task_dir, {"commit": "abc", "msg": "hi"})
    assert ticket.startswith("t-")
    found = q.find(task_dir, ticket)
    assert found["_state"] == q.PENDING
    assert found["commit"] == "abc"
    assert found["enqueued_at"]


def test_enqueue_keeps_supplied_ticket(task_dir):
    t = q.enqueue(task_dir, {"ticket": "seed", "commit": "s"})
    assert t == "seed"


def test_new_ticket_numbering(task_dir):
    q.enqueue(task_dir, {})
    q.enqueue(task_dir, {})
    nt = q.new_ticket(task_dir)
    assert nt.startswith("t-0002-")


def test_list_pending_and_position(task_dir):
    t1 = q.enqueue(task_dir, {"n": 1})
    t2 = q.enqueue(task_dir, {"n": 2})
    pend = q.list_pending(task_dir)
    assert [p["n"] for p in pend] == [1, 2]
    assert q.position(task_dir, t1) == 1
    assert q.position(task_dir, t2) == 2
    assert q.position(task_dir, "nope") == 0


def test_claim_and_complete(task_dir):
    t = q.enqueue(task_dir, {"commit": "x"})
    claimed = q.claim(task_dir)
    assert claimed["ticket"] == t
    assert q.find(task_dir, t)["_state"] == q.RUNNING
    q.complete(task_dir, t, {"status": "ok", "score": 0.5})
    done = q.find(task_dir, t)
    assert done["_state"] == q.DONE
    assert done["result"]["status"] == "ok"
    assert done["completed_at"]
    # the running directory should now be empty
    assert not list(q.qdir(task_dir, q.RUNNING).glob("*.json"))


def test_claim_empty_returns_none(task_dir):
    assert q.claim(task_dir) is None


def test_find_missing_returns_none(task_dir):
    assert q.find(task_dir, "ghost") is None
