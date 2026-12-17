"""flame_chase -- multi-agent round-robin relay (DESIGN §5.2).

Essentially the multi-agent version of ralph_loop: the members of the `agents` list take
turns, and round i is played by `agents[i % len(agents)]`. **Strictly serial**: only one
agent runs at any moment, so there are no concurrent-write conflicts. Switching agents =
a brand-new context; everything from the previous turn is handed over via state/ -- so
STATE.md matters even more here than in ralph_loop (it is the only handoff medium).
"""

from hiker import util
from hiker.flow import Flow, TaskHandle

STATE_INIT = """# STATE -- relay handoff

<!-- This is the only handoff medium of the relay. The next turn is played by an agent that
     knows nothing about you (possibly a different model); it can only see this file + the
     last few JOURNAL entries. Spell everything out. -->

## Current implementation (what it is, and why it is written this way)
(not started yet)

## Best score
(none yet)

## Ruled out / dead ends (with reasons)
(none)

## Advice for the next turn
Read SPEC.md and the task's reference first, and determine what kind of bottleneck it is.
"""

JOURNAL_INIT = """# JOURNAL -- relay log

<!-- Append at the end of each turn: ### Leg N -- <agent name> (UTC) -- one-line conclusion -->
"""


class FlameChase(Flow):
    name = "flame_chase"

    def run(self, task: TaskHandle) -> None:
        task.ensure_state("STATE.md", STATE_INIT)
        task.ensure_state("JOURNAL.md", JOURNAL_INIT)
        roster = ", ".join(f"{a.name}({a.driver.model})" for a in task.agents)
        task.log(f"relay roster: {roster}")

        n = 0
        while task.budget.remaining > self.min_round_secs:
            agent = task.agents[n % len(task.agents)]
            n += 1
            nxt = task.agents[n % len(task.agents)]
            rt = self.round_timeout(task)
            prompt = task.render(
                "round.md",
                ROUND=n, AGENT_NAME=agent.name, AGENT_MODEL=agent.driver.model,
                ROSTER=roster, NEXT_AGENT=f"{nxt.name}({nxt.driver.model})",
                ROUND_HUMAN=util.human_secs(rt),
            )
            task.round(agent, prompt, timeout=rt,
                       label=f"leg={n}")

            # The convergence check must span the whole roster: only when every agent made no
            # changes is there really nothing left to do
            if task.idle_streak >= max(self.max_idle, len(task.agents)):
                task.log(f"{task.idle_streak} consecutive turns with no changes "
                         f"(roster length {len(task.agents)}), converged")
                return task.finish("converged")
            if all(a.fail_streak >= int(self.cfg.get("max_infra_streak", 5)) for a in task.agents):
                return task.finish("infra_failure")
        task.finish("budget_exhausted")
