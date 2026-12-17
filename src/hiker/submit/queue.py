"""Submission queue (DESIGN §6.3).

Submits are infrequent, need no streaming stdout, and need no liveness signal of the
"return the GPU immediately when killed" kind, so this is a **file queue** rather than a
socket -- the request file itself is the audit record.
It also means the submission path does not depend on the gpu_runner daemon.
"""

from __future__ import annotations

import os
import pathlib
import uuid
from typing import Any, Dict, List, Optional

from .. import util

PENDING, RUNNING, DONE = "pending", "running", "done"


def qdir(task_dir: pathlib.Path, state: str) -> pathlib.Path:
    p = pathlib.Path(task_dir) / "queue" / state
    p.mkdir(parents=True, exist_ok=True)
    return p


def new_ticket(task_dir: pathlib.Path) -> str:
    n = len(list(qdir(task_dir, PENDING).glob("*.json"))) + len(
        list(qdir(task_dir, RUNNING).glob("*.json"))
    ) + len(list(qdir(task_dir, DONE).glob("*.json")))
    return f"t-{n:04d}-{uuid.uuid4().hex[:4]}"


def _fifo(d: pathlib.Path) -> List[pathlib.Path]:
    """Sort pending by enqueue order. Two back-to-back enqueues can share an mtime (observed
    on macOS), making a pure mtime sort random; ties fall back to the file name -- auto
    ticket ids t-NNNN- increase monotonically."""
    return sorted(d.glob("*.json"), key=lambda p: (p.stat().st_mtime_ns, p.name))


def enqueue(task_dir: pathlib.Path, payload: Dict[str, Any]) -> str:
    ticket = payload.get("ticket") or new_ticket(task_dir)
    payload = dict(payload, ticket=ticket, enqueued_at=util.now_iso())
    util.write_json(qdir(task_dir, PENDING) / f"{ticket}.json", payload)
    return ticket


def position(task_dir: pathlib.Path, ticket: str) -> int:
    files = _fifo(qdir(task_dir, PENDING))
    for i, f in enumerate(files):
        if f.stem == ticket:
            return i + 1
    return 0


def list_pending(task_dir: pathlib.Path) -> List[Dict[str, Any]]:
    files = _fifo(qdir(task_dir, PENDING))
    return [util.read_json(f, {}) for f in files]


def claim(task_dir: pathlib.Path) -> Optional[Dict[str, Any]]:
    """Atomically move the oldest pending ticket to running. Concurrent brokers are
    deduplicated by the atomicity of os.rename."""
    with util.file_lock(pathlib.Path(task_dir) / "queue" / ".claim"):
        files = _fifo(qdir(task_dir, PENDING))
        for f in files:
            dst = qdir(task_dir, RUNNING) / f.name
            try:
                os.rename(f, dst)
            except OSError:
                continue
            return util.read_json(dst, {})
    return None


def complete(task_dir: pathlib.Path, ticket: str, result: Dict[str, Any]) -> None:
    src = qdir(task_dir, RUNNING) / f"{ticket}.json"
    payload = util.read_json(src, {}) or {}
    payload["result"] = result
    payload["completed_at"] = util.now_iso()
    util.write_json(qdir(task_dir, DONE) / f"{ticket}.json", payload)
    src.unlink(missing_ok=True)


def find(task_dir: pathlib.Path, ticket: str) -> Optional[Dict[str, Any]]:
    for state in (DONE, RUNNING, PENDING):
        f = qdir(task_dir, state) / f"{ticket}.json"
        if f.exists():
            d = util.read_json(f, {}) or {}
            d["_state"] = state
            return d
    return None
