"""Pin the deadline-declaration convention for flow prompts (docs/flow_abstraction.md §2.1).

The "per-round cap" the agent sees must equal the real kill point: every round
template must contain the `{{ROUND_HUMAN}}` placeholder, and every `task.render(...)`
call must pass `ROUND_HUMAN=`. The original five flows used to give only the whole
task's remaining time; when the per-round cap was much smaller, the agent planned its
work around the wrong time budget (a 24h budget with 1800s rounds: killed at 30
minutes with no wrap-up at all).
Pure text checks, hermetic; does not import flow.py (they are not in the hiker package).
"""

from __future__ import annotations

import pathlib
import re

FLOWS_DIR = pathlib.Path(__file__).resolve().parents[1] / "flows"


def _flow_dirs():
    # search recursively: flows can be grouped in subdirectories (flows/ralph_loop_variants/<kind>/)
    return sorted(p.parent for p in FLOWS_DIR.rglob("flow.py"))


def _rel(flow: pathlib.Path) -> str:
    return flow.relative_to(FLOWS_DIR).as_posix()


def test_every_prompt_template_declares_round_cap():
    assert _flow_dirs(), f"no flows found: {FLOWS_DIR}"
    for flow in _flow_dirs():
        templates = sorted((flow / "prompts").glob("*.md"))
        assert templates, f"{_rel(flow)} has no prompt templates"
        for t in templates:
            assert "{{ROUND_HUMAN}}" in t.read_text(), (
                f"{t} is missing {{{{ROUND_HUMAN}}}} -- the agent cannot see this round's "
                f"deadline and will misjudge available time from the task's remaining budget"
            )


def test_every_render_call_passes_round_human():
    for flow in _flow_dirs():
        src = (flow / "flow.py").read_text()
        n_render = len(re.findall(r"task\.render\(", src))
        n_round_human = len(re.findall(r"ROUND_HUMAN\s*=", src))
        assert n_render > 0, f"{_rel(flow)}/flow.py has no task.render call?"
        assert n_round_human >= n_render, (
            f"{_rel(flow)}/flow.py has {n_render} task.render calls but only "
            f"{n_round_human} pass ROUND_HUMAN=; the prompt rendered by the missing one "
            f"keeps the literal '{{{{ROUND_HUMAN}}}}'"
        )
