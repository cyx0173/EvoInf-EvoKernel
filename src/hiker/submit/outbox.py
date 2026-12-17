"""Agent -> host outbox.

**Why it exists**: inside the agent container, `tasks/<task>/ledger/`, `queue/`, `task/`
and the run-level `ledger/`, `state.json` are all **read-only** mounts
(`infra/container.py:protected_paths`). Previously `hiker selftest` appended straight to
`ledger/selftest.csv` and `hiker submit` wrote tickets straight into `queue/pending/` --
meaning an agent that wanted to bypass quota/interval could just drop a json into pending,
and could edit `submissions.csv` too. Both are now done by the host on the agent's behalf:

    in the container (ledger not writable)  host broker thread (every poll cycle)
    --------------------------------------  -------------------------------------
    selftest -> outbox/selftest/<id>.json   --> appended as-is to ledger/selftest.csv
    submit   -> outbox/submit/<id>.json     --> **re-check quota/interval** under lock
                                                -> enqueue pending
             <- outbox/reply/<id>.json      <-- {ok, ticket | error}

* Which path is taken is decided by `is_direct()`: ledger dir writable = host / unit test /
  manual debugging, write directly as before; read-only = inside the agent container, use
  the outbox. **Not based on environment variables** -- the agent cannot change mounts,
  but it can change env.
* The host claims a request via `os.rename` (`.json` -> `.claimed`); a client that times
  out withdraws via `unlink`. Only one of the two can succeed on the same file, so
  "withdrawal succeeded = definitely not enqueued" is reliable.
* The outbox itself is agent-writable, so the agent **can forge** selftest rows and the
  precheck summary -- the former is a non-authoritative record anyway, and the latter at
  most lets it waste its own quota on a commit that fails; **quota and interval cannot be
  forged**, since the host checks them right before enqueueing.
"""

from __future__ import annotations

import contextlib
import os
import pathlib
import re
import time
import uuid
from typing import Any, Callable, Dict, Optional

from .. import util
from ..flow import vcs
from ..orchestrator import ledger
from . import queue as q, quota

SELFTEST, SUBMIT, REPLY = "selftest", "submit", "reply"
#: How long to keep waiting for a reply after a failed withdrawal (host already claimed it).
#: Between claim and reply there is only one quota check + a file write.
CLAIMED_GRACE_S = 60
#: The host takes only these fields from a request and drops the rest; task_id / commit_ts
#: are computed by the host.
_MSG_MAX, _AGENT_MAX = 500, 64
_COMMIT_RE = re.compile(r"[0-9a-f]{40}")


def box(task_dir: pathlib.Path, kind: str) -> pathlib.Path:
    p = pathlib.Path(task_dir) / "outbox" / kind
    p.mkdir(parents=True, exist_ok=True)
    return p


def ensure(task_dir: pathlib.Path) -> None:
    for k in (SELFTEST, SUBMIT, REPLY):
        box(task_dir, k)


def is_direct(task_dir: pathlib.Path) -> bool:
    """Ledger writable -> write directly (host side); read-only -> use the outbox
    (inside the agent container)."""
    led = pathlib.Path(task_dir) / "ledger"
    return os.access(led if led.is_dir() else pathlib.Path(task_dir), os.W_OK)


def _rid() -> str:
    # the time prefix makes the host process requests in posting order (the precheck
    # selftest row precedes its submit request)
    return f"{time.strftime('%Y%m%dT%H%M%S', time.gmtime())}-{os.getpid()}-{uuid.uuid4().hex[:6]}"


# ---------------------------------------------------------------- container side
def post_selftest(task_dir: pathlib.Path, row: Dict[str, Any]) -> str:
    rid = _rid()
    util.write_json(box(task_dir, SELFTEST) / f"{rid}.json", row)
    return rid


def post_submit(task_dir: pathlib.Path, req: Dict[str, Any]) -> str:
    rid = _rid()
    util.write_json(box(task_dir, SUBMIT) / f"{rid}.json", req)
    return rid


def await_reply(task_dir: pathlib.Path, rid: str, timeout: float,
                poll: float = 1.0) -> Optional[Dict[str, Any]]:
    """Wait for the host's reply. Returns the reply dict; on timeout with a **successful
    withdrawal** returns None (definitely not enqueued); on timeout where the host already
    claimed the request and no reply arrives within the grace period, returns
    ``{"ok": None}`` (state unknown)."""
    reply = box(task_dir, REPLY) / f"{rid}.json"
    req = box(task_dir, SUBMIT) / f"{rid}.json"
    deadline = time.time() + timeout
    withdrawn_tried = False
    while True:
        d = util.read_json(reply, None)
        if isinstance(d, dict):
            with contextlib.suppress(OSError):
                reply.unlink()
            return d
        if time.time() >= deadline:
            if withdrawn_tried:
                return {"ok": None}
            withdrawn_tried = True
            try:
                req.unlink()
                return None
            except FileNotFoundError:
                deadline = time.time() + CLAIMED_GRACE_S
        time.sleep(poll)


# ---------------------------------------------------------------- host side
def _claim(f: pathlib.Path) -> Optional[pathlib.Path]:
    dst = f.with_suffix(".claimed")
    try:
        os.rename(f, dst)
    except OSError:
        return None   # the client just withdrew it, or another broker got there first
    return dst


def handle_submit(task_dir: pathlib.Path, req: Any) -> Dict[str, Any]:
    """Host enqueues on the agent's behalf: field whitelist + the commit must really exist
    in the submit repo + quota/interval re-checked under the lock."""
    task_dir = pathlib.Path(task_dir)
    if not isinstance(req, dict):
        return {"ok": False, "error": "request is not a JSON object"}
    commit = str(req.get("commit", ""))
    repo = task_dir / "submit"
    commit_ts = vcs.commit_time(repo, commit) if _COMMIT_RE.fullmatch(commit) else ""
    if not commit_ts:
        return {"ok": False, "error": f"commit {commit[:12]!r} not found in the submit repo"}
    m = util.read_json(task_dir / "task" / "manifest.json", {}) or {}
    pre = req.get("precheck")
    with util.file_lock(task_dir / "queue" / ".quota"):
        used, err = quota.check(task_dir, m)
        if err:
            return {"ok": False, "error": err}
        ticket = q.enqueue(task_dir, {
            "task_id": m.get("task_id", ""), "commit": commit, "commit_ts": commit_ts,
            "msg": str(req.get("msg", ""))[:_MSG_MAX],
            "agent": str(req.get("agent", ""))[:_AGENT_MAX],
            "precheck": pre if isinstance(pre, dict) else None,
            "via": "outbox",
        })
    return {"ok": True, "ticket": ticket, "quota": list(used)}


def ingest(task_dir: pathlib.Path, log: Optional[Callable[[str], None]] = None) -> int:
    """Process every request in this task's outbox and return the count. selftest first,
    then submit (so the precheck row hits the ledger first)."""
    task_dir = pathlib.Path(task_dir)
    root = task_dir / "outbox"
    if not root.is_dir():
        return 0
    n = 0
    for f in sorted((root / SELFTEST).glob("*.json")):
        c = _claim(f)
        if c is None:
            continue
        row = util.read_json(c, None)
        if isinstance(row, dict):
            ledger.append_selftest(task_dir, row)   # append_csv's extrasaction = header whitelist
            n += 1
        c.unlink(missing_ok=True)
    for f in sorted((root / SUBMIT).glob("*.json")):
        c = _claim(f)
        if c is None:
            continue
        reply = handle_submit(task_dir, util.read_json(c, None))
        util.write_json(box(task_dir, REPLY) / f"{f.stem}.json", reply)
        c.unlink(missing_ok=True)
        if log:
            log(f"{task_dir.name} ingest submit {f.stem} -> "
                + (f"enqueued {reply['ticket']}" if reply.get("ok")
                   else f"rejected: {reply.get('error')}"))
        n += 1
    return n
