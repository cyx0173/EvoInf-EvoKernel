from __future__ import annotations

import time

from conftest import add_submission

from hiker.cli import main
from hiker.submit import queue as q

MAN = {"submit_policy": {"max_submissions": 3, "min_interval_seconds": 120}}


def _stamp(delta=0):
    return time.strftime("%Y-%m-%dT%H:%M:%SZ",
                         time.gmtime(time.time() - delta - time.timezone))


def test_quota_ok_when_empty(task_dir):
    quota, err = main._quota_check(task_dir, MAN)
    assert err is None
    assert quota == (0, 3)


def test_quota_exhausted(task_dir):
    for i in range(3):
        add_submission(task_dir, seq=i, ticket=f"t{i}", ts_submit=_stamp(9999))
    quota, err = main._quota_check(task_dir, MAN)
    assert quota is None
    assert "quota exhausted" in err


def test_quota_counts_inflight(task_dir):
    add_submission(task_dir, seq=0, ticket="t0", ts_submit=_stamp(9999))
    q.enqueue(task_dir, {"commit": "c1"})
    q.enqueue(task_dir, {"commit": "c2"})
    quota, err = main._quota_check(task_dir, MAN)
    assert quota is None and "in flight" in err


def test_quota_min_interval(task_dir):
    add_submission(task_dir, seq=0, ticket="t0", ts_submit=_stamp(5))
    quota, err = main._quota_check(task_dir, MAN)
    assert quota is None
    assert "minimum interval" in err


def test_quota_seed_rows_not_counted(task_dir):
    add_submission(task_dir, seq=0, ticket="seed", ts_submit=_stamp(9999))
    quota, err = main._quota_check(task_dir, MAN)
    assert err is None
    assert quota == (0, 3)
