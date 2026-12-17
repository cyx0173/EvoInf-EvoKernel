"""Pin the "use the full working time" contract of the two `critic` flows.

The critic variants differ from their `basic` siblings in only two ways: no convergence
exit, and an infrastructure circuit breaker defaulting to 30. The prompt must carry three
hard constraints (CuTe DSL + IKET, do not blindly trust earlier rounds, SM100 portability)
plus the mandatory per-round "Constraint compliance this run" observation point.
Plain-text checks, hermetic, does not import flow.py.
"""

from __future__ import annotations

import pathlib

import pytest

FLOWS_DIR = pathlib.Path(__file__).resolve().parents[1] / "flows"
# (directory under flows/, the flow's `name` attribute)
CRITIC = [
    ("ralph_loop_variants/critic", "ralph_loop_critic"),
    ("flame_chase_variants/critic", "flame_chase_critic"),
]


@pytest.mark.parametrize("path,name", CRITIC)
def test_critic_flow_never_finishes_converged(path, name):
    src = (FLOWS_DIR / path / "flow.py").read_text()
    assert f'name = "{name}"' in src
    assert 'finish("converged")' not in src, f"{path} re-added the convergence exit"
    assert 'finish("budget_exhausted")' in src
    assert "DEFAULT_MAX_INFRA_STREAK = 30" in src


@pytest.mark.parametrize("path,name", CRITIC)
def test_critic_prompt_carries_hard_constraints(path, name):
    text = (FLOWS_DIR / path / "prompts" / "round.md").read_text()
    for needle in ("Do not blindly trust earlier rounds", "CuTe DSL", "IKET", "SM100 GPUs",
                   "sm_100f", "Constraint compliance this run", "SM100 portability self-check"):
        assert needle in text, f"{path} prompt is missing '{needle}'"
    # Batch-specific placeholders / files must not end up in a published flow
    assert "__OP_BACKGROUND__" not in text
    assert "TASK_prev" not in text
