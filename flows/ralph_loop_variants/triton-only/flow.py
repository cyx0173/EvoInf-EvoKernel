"""ralph_loop -- single-agent loop (DESIGN §5.1).

One agent runs many rounds serially; all cross-round memory lives in files under state/.
flame_chase with `len(agents) == 1` is equivalent to it -- both use the same SDK round
primitives, so all that is left here is "who plays, and when to stop".
"""

from hiker import util
from hiker.flow import Flow, TaskHandle

STATE_INIT = """# STATE -- current best solution and conclusions

<!-- This is the cross-round memory. Update it at the end of each round: what the current
     implementation is, the best score, directions ruled out, next steps. -->

## Current implementation
(not started yet)

## Best score
(none yet)

## Ruled out / dead ends
(none)

## Next steps
Read SPEC.md and the task's reference first, and determine what kind of bottleneck it is.
"""

JOURNAL_INIT = """# JOURNAL -- per-round log

<!-- Append one entry per round: ### Round N (UTC) -- one-line conclusion;
     body: changes / data / conclusion / next steps. -->
"""


class RalphLoop(Flow):
    name = "ralph_loop"

    def run(self, task: TaskHandle) -> None:
        task.ensure_state("STATE.md", STATE_INIT)
        task.ensure_state("JOURNAL.md", JOURNAL_INIT)
        agent = task.agents[0]
        n = 0
        while task.budget.remaining > self.min_round_secs:
            n += 1
            rt = self.round_timeout(task)
            prompt = task.render("round.md", ROUND=n, AGENT_NAME=agent.name,
                                 ROUND_HUMAN=util.human_secs(rt))
            task.round(agent, prompt, timeout=rt)
            if task.idle_streak >= self.max_idle:
                task.log(f"{task.idle_streak} consecutive rounds with no changes, converged")
                return task.finish("converged")
            if agent.fail_streak >= int(self.cfg.get("max_infra_streak", 5)):
                return task.finish("infra_failure")
        task.finish("budget_exhausted")
