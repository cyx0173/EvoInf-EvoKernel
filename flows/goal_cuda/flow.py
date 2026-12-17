"""goal_cuda -- hand the whole task to claude's `/goal` mode; language fixed to CUDA C++.

The only difference from `ralph_loop` is **who decides when to stop**:
  - ralph_loop: the flow sends one prompt per round, the agent exits after one
    round, and the flow judges convergence;
  - goal_cuda: the prompt starts with `/goal <goal>`, claude installs its own
    Stop hook and does not stop until the goal is met -- it drives many steps
    within one round; the flow only provides the budget, enforces timeouts,
    and hands off between rounds.

So there is **no convergence check** here (`/goal` already means "don't stop
until done"); it only stops when the budget is exhausted or on consecutive
infrastructure failures. Rounds still exist: a single round is force-killed at
`max_round_secs`, and the next round picks up from STATE.md and JOURNAL.md
under state/.

The deliverable language is fixed to `cuda_cpp`, with no multi-level lowering
-- the control group for the lower-* series.
"""

from hiker import util
from hiker.flow import Flow, TaskHandle

STATE_INIT = """# STATE -- current best solution and conclusions

<!-- Cross-round memory. Update at the end of each round: current implementation,
     best result, disproven directions, next step. -->

## Current implementation
(not started)

## Best result
(none yet)

## Disproven / dead ends
(none)

## Next step
First read SPEC.md and the task's reference, identify the bottleneck, then write the
first CUDA kernel.
"""

JOURNAL_INIT = """# JOURNAL -- per-round log

<!-- Append each round: ### Round N (UTC) -- one-line conclusion;
     body: changes / data / conclusion / next step. -->
"""


class GoalCuda(Flow):
    name = "goal_cuda"

    def run(self, task: TaskHandle) -> None:
        task.ensure_state("STATE.md", STATE_INIT)
        task.ensure_state("JOURNAL.md", JOURNAL_INIT)
        agent = task.agents[0]
        n = 0
        while task.budget.remaining > self.min_round_secs:
            n += 1
            rt = self.round_timeout(task)
            prompt = task.render("round.md", ROUND=n, AGENT_NAME=agent.name,
                                 ROUND_HUMAN=util.human_secs(rt),
                                 REMAINING_HUMAN=util.human_secs(task.budget.remaining),
                                 BUDGET_HUMAN=util.human_secs(task.budget.total))
            task.round(agent, prompt, timeout=rt)
            # **No convergence check**: /goal means keep going until the goal is met;
            # idling is its own responsibility. Only guard against consecutive
            # infrastructure failures (model-side faults / gateway down), so the
            # budget isn't burned on retries.
            if agent.fail_streak >= int(self.cfg.get("max_infra_streak", 30)):
                return task.finish("infra_failure")
        task.finish("budget_exhausted")
