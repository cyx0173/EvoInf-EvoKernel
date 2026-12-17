"""Submission quota / minimum-interval check -- one shared definition used by the agent-side
`hiker submit` and the host-side intake (`outbox.ingest`).

The agent-side check is only an "early reject" (saves a GPU for the pre-submit selftest);
**the authoritative check is on the host**: ledger/ and queue/ are read-only inside the
agent container, so only the host can enqueue, and therefore only the host decides quota.
"""

from __future__ import annotations

import pathlib
import time
from typing import Optional, Tuple

from ..orchestrator import ledger
from . import queue as q


def check(task_dir: pathlib.Path, m: dict) -> Tuple[Optional[Tuple[int, int]], Optional[str]]:
    """Return ((used+in-flight, limit), None) or (None, rejection reason).
    Read-only, no locking -- the caller holds the lock."""
    pol = m.get("submit_policy", {})
    maxn = int(pol.get("max_submissions", 50))
    mini = int(pol.get("min_interval_seconds", 120))
    rows = ledger.submissions(task_dir)
    used = len([r for r in rows if r.get("ticket") != "seed"])
    inflight = len(q.list_pending(task_dir)) + len(list(q.qdir(task_dir, q.RUNNING).glob("*.json")))
    if used + inflight >= maxn:
        return None, (f"submission quota exhausted ({used} evaluated + {inflight} in flight"
                      f" / limit {maxn}).")
    stamps = [r.get("ts_submit", "") for r in rows if r.get("ticket") != "seed"]
    stamps += [p.get("enqueued_at", "") for p in q.list_pending(task_dir)]
    last = max((s for s in stamps if s), default="")
    if last:
        try:
            dt = (time.time() - time.mktime(time.strptime(last, "%Y-%m-%dT%H:%M:%SZ"))
                  + time.timezone)
            if dt < mini:
                return None, (f"only {int(dt)}s since the last submission; minimum interval "
                              f"is {mini}s, wait {int(mini - dt)}s more.")
        except ValueError:
            pass
    return (used + inflight, maxn), None
