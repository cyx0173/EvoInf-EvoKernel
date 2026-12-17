from __future__ import annotations

import json

from hiker.flow import budget


def test_budget_lifecycle():
    b = budget.Budget(100)
    assert b.total == 100.0
    assert 0 <= b.elapsed < 5
    assert 95 < b.remaining <= 100
    assert not b.exhausted


def test_budget_exhausted():
    b = budget.Budget(0)
    assert b.remaining == 0.0
    assert b.exhausted


def test_classify_timeout():
    assert budget.classify(0, "stuff", timed_out=True, changed=True) == budget.TIMEOUT


def test_classify_apifail_nonzero_rc():
    assert budget.classify(1, "output", timed_out=False, changed=True) == budget.APIFAIL


def test_classify_apifail_empty_output():
    assert budget.classify(0, "   ", timed_out=False, changed=True) == budget.APIFAIL


def test_classify_apifail_on_hint_short():
    assert budget.classify(0, "API Error: overloaded", timed_out=False,
                           changed=False) == budget.APIFAIL


def test_classify_long_text_with_hint_not_apifail():
    text = "rate limit " + "x" * 3000  # >2000 -> the hint does not count as apifail
    assert budget.classify(0, text, timed_out=False, changed=True) == budget.OK


def test_classify_ok_vs_idle():
    assert budget.classify(0, "did work", timed_out=False, changed=True) == budget.OK
    assert budget.classify(0, "no change", timed_out=False, changed=False) == budget.IDLE


# ---- stream-json (claude --output-format stream-json) ----
# Once the driver always enables stream-json, the old "keyword + whole text < 2000"
# heuristic never matches on claude turns (any NDJSON assistant message exceeds 2000).
# These cases pin the new path: turn success is read only from the last type=result
# event, without scanning the whole text.

def _stream(*events, header=True, sentinel=True):
    lines = ["### hiker round: driver=claude model=m"] if header else []
    lines += [json.dumps(e) for e in events]
    if sentinel:
        lines.append("### hiker round end rc=0")
    return "\n".join(lines) + "\n"


_INIT = {"type": "system", "subtype": "init", "session_id": "s1"}
_ASSISTANT = {"type": "assistant", "message": {"content": [{"type": "text", "text": "x" * 4000}]}}


def test_is_stream_json_detection():
    assert budget.is_stream_json(_stream(_INIT))
    # plain-text codex / script output must not be misdetected
    assert not budget.is_stream_json("plain text\nmore lines\n")
    # a non-JSON line starting with a brace does not count either
    assert not budget.is_stream_json("{not json at all\n")


def test_classify_stream_json_success():
    text = _stream(_INIT, _ASSISTANT, {"type": "result", "subtype": "success", "is_error": False})
    assert budget.classify(0, text, timed_out=False, changed=True) == budget.OK
    assert budget.classify(0, text, timed_out=False, changed=False) == budget.IDLE


def test_classify_stream_json_error_is_apifail():
    """Key regression: an error result event + a very long stream. The old heuristic
    never matched here (text far over 2000 bytes) and judged the failed round ok --
    so the flow neither backed off nor downgraded effort."""
    text = _stream(_INIT, _ASSISTANT,
                   {"type": "result", "subtype": "error_during_execution", "is_error": True})
    assert len(text) > 2000
    assert budget.classify(0, text, timed_out=False, changed=True) == budget.APIFAIL
    # is_error missing but subtype not success: also a failure
    text2 = _stream(_INIT, {"type": "result", "subtype": "error_max_turns"})
    assert budget.classify(0, text2, timed_out=False, changed=True) == budget.APIFAIL


def test_classify_stream_json_truncated_has_no_result():
    """Turn did not finish (stream truncated) = no result event = failure.
    The timeout path returns TIMEOUT at the top of classify and never gets here."""
    text = _stream(_INIT, _ASSISTANT, sentinel=False)
    assert budget.classify(0, text, timed_out=False, changed=True) == budget.APIFAIL
    assert budget.classify(0, text, timed_out=True, changed=True) == budget.TIMEOUT


def test_stream_json_result_skips_trailing_sentinel():
    """The result is followed by the container's sentinel line, so looking only at
    the last line is not enough."""
    text = _stream(_INIT, {"type": "result", "subtype": "success", "is_error": False})
    ev = budget.stream_json_result(text)
    assert ev and ev["subtype"] == "success"
    assert budget.stream_json_result(_stream(_INIT)) is None


def test_classify_plain_text_path_unchanged():
    """codex / script drivers still take the old path, unchanged."""
    assert not budget.is_stream_json("API Error: overloaded")
    assert budget.classify(0, "API Error: overloaded", timed_out=False,
                           changed=True) == budget.APIFAIL


def test_backoff_seconds():
    assert budget.backoff_seconds(0) == 30.0
    assert budget.backoff_seconds(1) == 30.0
    assert budget.backoff_seconds(2) == 60.0
    assert budget.backoff_seconds(3) == 120.0
    assert budget.backoff_seconds(100) == 600.0  # capped


def test_degrade_effort():
    assert budget.degrade_effort("max") == "high"
    assert budget.degrade_effort("high") == "medium"
    assert budget.degrade_effort("low") == "low"  # already at the bottom
    assert budget.degrade_effort(None) is None
    assert budget.degrade_effort("weird") == "weird"


def test_round_result_infra_failure():
    r = budget.RoundResult(kind=budget.APIFAIL, rc=1, duration_s=1.0)
    assert r.infra_failure
    ok = budget.RoundResult(kind=budget.OK, rc=0, duration_s=1.0)
    assert not ok.infra_failure


# ------------------------------------------- agy stream-json classification ----

def _agy_log(*events) -> str:
    head = "### hiker round: driver=agy model=gemini-4-neon\n"
    return head + "".join(json.dumps(e) + "\n" for e in events)


def _agy_result(status: str) -> dict:
    return {"event": "result", "result": {"conversation_id": "c", "status": status}}


def test_agy_stream_json_detected_and_ok():
    """agy keys its NDJSON `event`, not claude's `type`, so without its own probe a
    large agy log would fall through to the <2000-byte keyword heuristic and every
    failed round would be scored ok/idle."""
    text = _agy_log({"event": "init", "init": {"model": "m"}},
                    {"event": "step_update", "step_update": {"step_type": "tool"}},
                    _agy_result("SUCCESS"))
    assert budget.is_agy_stream_json(text)
    assert not budget.is_stream_json(text)
    assert budget.classify(0, text, timed_out=False, changed=True) == budget.OK
    assert budget.classify(0, text, timed_out=False, changed=False) == budget.IDLE


def test_agy_non_success_result_is_apifail():
    # WAITING is the dangerous one: a headless run blocked on a permission prompt
    # still exits 0, so rc alone would call it a clean idle round.
    for status in ("ERROR", "CANCELED", "WAITING", "INVALID"):
        text = _agy_log({"event": "init"}, _agy_result(status))
        assert budget.classify(0, text, timed_out=False, changed=True) == budget.APIFAIL


def test_agy_truncated_stream_is_apifail():
    text = _agy_log({"event": "init"}, {"event": "step_update"})
    assert budget.agy_stream_json_result(text) is None
    assert budget.classify(0, text, timed_out=False, changed=True) == budget.APIFAIL


def test_agy_result_without_payload():
    text = _agy_log({"event": "init"}, {"event": "result"})
    assert budget.agy_stream_json_result(text) == {}
    assert budget.classify(0, text, timed_out=False, changed=True) == budget.APIFAIL


def test_agy_result_survives_the_container_sentinel_line():
    text = (_agy_log({"event": "init"}, _agy_result("SUCCESS"))
            + "### hiker round end rc=0 nonce=x\n")
    assert budget.classify(0, text, timed_out=False, changed=True) == budget.OK
