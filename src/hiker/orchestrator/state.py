"""Run-level persistent state (DESIGN §4.4 / §11).

The circuit-breaker counter must live in a **file**, not in process memory -- in the
previous system `dead_streak` was a shell local variable, reset to zero on each of 7
launcher starts, so the breaker could never trip (DESIGN §1.2).
"""

from __future__ import annotations

import pathlib
from typing import Any, Dict, Optional

from .. import util


class RunState:
    def __init__(self, run_dir: pathlib.Path):
        self.run_dir = pathlib.Path(run_dir)
        self.path = self.run_dir / "state.json"

    def _load(self) -> Dict[str, Any]:
        return util.read_json(self.path, None) or {
            "run_id": self.run_dir.name,
            "started_at": util.now_iso(),
            "dead_streak": 0,
            "aborted": False,
            "abort_reason": None,
            "tasks": {},
        }

    def read(self) -> Dict[str, Any]:
        return self._load()

    def update(self, fn) -> Dict[str, Any]:
        """Read-modify-write under the lock. fn(state) mutates in place."""
        with util.file_lock(self.path):
            st = self._load()
            fn(st)
            st["updated_at"] = util.now_iso()
            util.write_json(self.path, st)
            return st

    # ---- convenience helpers ----
    def task(self, task_id: str) -> Dict[str, Any]:
        return self._load()["tasks"].get(task_id, {})

    def set_task(self, task_id: str, **fields) -> None:
        def f(st):
            st["tasks"].setdefault(task_id, {}).update(fields)

        self.update(f)

    def bump_attempt(self, task_id: str) -> int:
        box = {}

        def f(st):
            t = st["tasks"].setdefault(task_id, {})
            t["attempts"] = int(t.get("attempts", 0)) + 1
            t["last_start"] = util.now_iso()
            box["n"] = t["attempts"]

        self.update(f)
        return box["n"]

    def record_verdict(self, task_id: str, verdict: str, *,
                       dead: bool, max_dead: int) -> Dict[str, Any]:
        box = {}

        def f(st):
            t = st["tasks"].setdefault(task_id, {})
            t["verdict"] = verdict
            t["last_end"] = util.now_iso()
            st["dead_streak"] = int(st.get("dead_streak", 0)) + 1 if dead else 0
            if max_dead > 0 and st["dead_streak"] >= max_dead:
                st["aborted"] = True
                st["abort_reason"] = (
                    f"{st['dead_streak']} consecutive tasks with zero output; likely an "
                    f"API/environment failure, not task difficulty"
                )
            box.update(st)

        self.update(f)
        return box

    @property
    def aborted(self) -> bool:
        return bool(self._load().get("aborted"))

    def abort_reason(self) -> Optional[str]:
        return self._load().get("abort_reason")
