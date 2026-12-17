"""Budget accounting and failure backoff (DESIGN §4.2)."""

from __future__ import annotations

import dataclasses
import json
import time
from typing import Optional


class Budget:
    def __init__(self, seconds: float):
        self.total = float(seconds)
        self.t0 = time.time()

    @property
    def elapsed(self) -> float:
        return time.time() - self.t0

    @property
    def remaining(self) -> float:
        return max(0.0, self.total - self.elapsed)

    @property
    def exhausted(self) -> bool:
        return self.remaining <= 0


# ---- round result classification (infra failure vs. real work) ----
OK, IDLE, APIFAIL, TIMEOUT = "ok", "idle", "apifail", "timeout"

_API_HINTS = (
    "API Error",
    "Connection error",
    "rate limit",
    "Internal server error",
    "overloaded_error",
    "fetch failed",
)


@dataclasses.dataclass
class RoundResult:
    kind: str
    rc: int
    duration_s: float
    agent: str = ""
    output_path: Optional[str] = None
    tail: str = ""
    changed: bool = False

    @property
    def infra_failure(self) -> bool:
        return self.kind == APIFAIL


def _json_lines(lines):
    """Yield the candidate lines that parse as a dict (an NDJSON log is mixed with
    the driver header line, the container sentinel line and occasional stderr, so
    we cannot assume every line is JSON)."""
    for line in lines:
        line = line.strip()
        if not line.startswith("{"):
            continue
        try:
            obj = json.loads(line)
        except ValueError:
            continue
        if isinstance(obj, dict):
            yield obj


def is_stream_json(text: str) -> bool:
    """Is this round log the NDJSON of `claude --output-format stream-json`?

    The first few dozen lines are enough: the first stream-json event is always
    `type=system` (`subtype=init`), preceded at most by the driver's own
    `### hiker round:` header line. codex / script driver output is plain text;
    this returns False for it and the old heuristic applies.
    """
    return any("type" in o for o in _json_lines(text.splitlines()[:40]))


def is_agy_stream_json(text: str) -> bool:
    """Same question for `agy --output-format stream-json`.

    agy emits its own NDJSON vocabulary keyed `event` (`init` / `step_update` /
    `result`) rather than claude's `type`, so the claude probe above does not see it
    and the <2000-byte keyword heuristic would never fire on a log this large. Its
    first event is always `init`.
    """
    return any("event" in o for o in _json_lines(text.splitlines()[:40]))


def agy_stream_json_result(text: str):
    """The `result` payload of the last agy `event=result`; None if the stream has none.

    Scanned backwards for the same reason as `stream_json_result`: the container
    sentinel line follows the last event.
    """
    for obj in _json_lines(reversed(text.splitlines()[-200:])):
        if obj.get("event") == "result":
            r = obj.get("result")
            return r if isinstance(r, dict) else {}
    return None


def stream_json_result(text: str):
    """Return the last `type=result` event; None if there is none (turn did not
    finish / log truncated).

    Scan the tail backwards: result is the last event of the stream, but it may be
    followed by the container's sentinel line `### hiker round end rc=`, so looking
    only at the last line is not enough.
    """
    for obj in _json_lines(reversed(text.splitlines()[-200:])):
        if obj.get("type") == "result":
            return obj
    return None


def classify(rc: int, output: str, *, timed_out: bool, changed: bool) -> str:
    if timed_out:
        return TIMEOUT
    text = output or ""
    if rc != 0 or not text.strip():
        return APIFAIL
    if is_stream_json(text):
        # **Don't keyword-scan an NDJSON stream**: the heuristic below requires the
        # whole text to be < 2000 bytes, and any single stream-json assistant message
        # is far larger, so it would never match -- rounds with real API errors would
        # be classified ok/idle, and the flow would neither back off nor downgrade
        # effort. Claude itself reports turn success in the final result event:
        # `is_error` true, or `subtype` not success (error_during_execution /
        # error_max_turns), is treated as an infra failure; no result event at all =
        # the turn did not finish, also a failure (a normal finish always has one, and
        # the timeout path already returned TIMEOUT at the top of this function).
        ev = stream_json_result(text)
        if ev is None or ev.get("is_error") or ev.get("subtype") != "success":
            return APIFAIL
        return OK if changed else IDLE
    if is_agy_stream_json(text):
        # agy's own report of the turn. `status` is one of SUCCESS / ERROR / CANCELED /
        # INTERRUPTED / INVALID / WAITING / RUNNING, and only SUCCESS means the turn
        # ran to completion -- in particular a run that ends WAITING on a permission
        # prompt exits 0, so rc alone would call it a clean idle round.
        ev = agy_stream_json_result(text)
        if ev is None or ev.get("status") != "SUCCESS":
            return APIFAIL
        return OK if changed else IDLE
    if any(h.lower() in text.lower() for h in _API_HINTS) and len(text.strip()) < 2000:
        return APIFAIL
    return OK if changed else IDLE


def backoff_seconds(streak: int, *, base: float = 30.0, cap: float = 600.0) -> float:
    return min(cap, base * (2 ** max(0, streak - 1)))


# ---- effort downgrade ladder: step down on repeated failures;
#      don't burn the whole budget on retries ----
EFFORT_LADDER = ["max", "high", "medium", "low"]


def degrade_effort(effort: Optional[str]) -> Optional[str]:
    if not effort or effort not in EFFORT_LADDER:
        return effort
    i = EFFORT_LADDER.index(effort)
    return EFFORT_LADDER[min(i + 1, len(EFFORT_LADDER) - 1)]
