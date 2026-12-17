"""flame_chase_critic -- the "use the full working time" variant of flame_chase.

Multi-agent round-robin relay. The scheduling shape is identical to
flows/flame_chase_variants/basic; it only relaxes two things, so the agents use up the budget:

1. **The "N consecutive turns with no changes -> converged" exit is removed.** Idle turns are
   only logged; the relay continues. Several turns without a speedup mean the direction is
   wrong, not that the ceiling is reached (the first section of the prompt says the same).
2. **The infrastructure circuit breaker is relaxed**: `max_infra_streak` defaults to 30
   (flame_chase uses 5), and **all** agents must be failing at the same time before the task
   stops -- so that sporadic bursts of apifail from a relay provider do not end the task
   early. An explicit setting in run.yaml still takes precedence.

Only two exits remain: budget exhausted, and the relaxed circuit breaker above.
The per-turn cap still comes from `Flow.round_timeout()`; for a multi-turn relay set
`max_round_secs` in run.yaml (e.g. 10800 = 3h).

The prompt (prompts/round.md) is a generalized version of a run-specific prompt, with three
hard constraints: CuTe DSL + IKET, do not blindly trust earlier rounds, portability to
SM100 GPUs.
"""

from hiker import util
from hiker.flow import Flow, TaskHandle

DEFAULT_MAX_INFRA_STREAK = 30

STATE_INIT = """# STATE — handoff baton

<!-- This is the only handoff medium of the relay. The next turn is an agent that knows
     nothing about you (possibly a different model); it can only see this file + the last
     few JOURNAL entries. Spell everything out. -->

## Current implementation (what it is, why it is written this way)
(Not started yet; the starting point is SPEC.md and the seed commit in git)

## Best score
(See the seed row of submissions.csv, i.e. the baseline re-measured locally at the start
of this run)

## Disproven / dead ends (with reasons and how firmly rejected)
(none)

## Advice for the next turn
Read SPEC.md first (if prev/ exists, also read its first half), then go workload by workload
and find the ones with the largest gap to SOL.

## Constraint compliance this run
- Current best: (none)
- KernelWiki lookups this turn: (none)
- iket / ncu profiling conclusions this turn: (none)
- SM100 portability self-check: (none)
"""

JOURNAL_INIT = """# JOURNAL — relay log

<!-- Append at the end of each turn: ### Leg N — <agent name> (UTC) — one-line conclusion -->
"""


class FlameChaseCritic(Flow):
    name = "flame_chase_critic"

    def run(self, task: TaskHandle) -> None:
        task.ensure_state("STATE.md", STATE_INIT)
        task.ensure_state("JOURNAL.md", JOURNAL_INIT)
        roster = ", ".join(f"{a.name}({a.driver.model})" for a in task.agents)
        task.log(f"relay roster: {roster}")
        max_infra = int(self.cfg.get("max_infra_streak", DEFAULT_MAX_INFRA_STREAK))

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
            task.round(agent, prompt, timeout=rt, label=f"leg={n}")

            # No convergence check (see module docstring); idle turns are only logged
            if task.idle_streak >= max(self.max_idle, len(task.agents)):
                task.log(f"{task.idle_streak} consecutive turns with no changes "
                         "(plus flow does not stop on convergence; continuing the relay)")
            if all(a.fail_streak >= max_infra for a in task.agents):
                return task.finish("infra_failure")
        task.finish("budget_exhausted")
