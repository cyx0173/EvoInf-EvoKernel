"""ralph_loop_critic -- the "use the full working time" variant of ralph_loop.

Single agent, serial rounds. The scheduling shape is identical to
flows/ralph_loop_variants/basic; it only relaxes two things, so the agent uses up the budget:

1. **The "max_idle consecutive rounds with no changes -> converged" exit is removed.** Idle
   rounds are only logged; the next round starts.
2. **The infrastructure circuit breaker is relaxed**: `max_infra_streak` defaults to 30
   (ralph_loop uses 5). An explicit setting in run.yaml still takes precedence.

Only two exits remain: budget exhausted, and the relaxed circuit breaker above.
The per-round cap still comes from `Flow.round_timeout()` (default = half the total budget);
for more rounds, set `max_round_secs` in run.yaml.

The prompt (prompts/round.md) shares the same hard constraints as flame_chase_critic:
CuTe DSL + IKET, do not blindly trust earlier rounds, portability to SM100 GPUs.
"""

from hiker import util
from hiker.flow import Flow, TaskHandle

DEFAULT_MAX_INFRA_STREAK = 30

STATE_INIT = """# STATE — current best solution and conclusions

<!-- This is the cross-round memory. Overwrite it at the end of each round: what the current
     implementation is, best score, disproven directions, next step. -->

## Current implementation (what it is, why it is written this way)
(Not started yet; the starting point is SPEC.md and the seed commit in git)

## Best score
(See the seed row of submissions.csv, i.e. the baseline re-measured locally at the start
of this run)

## Disproven / dead ends (with reasons and how firmly rejected)
(none)

## Next step
Read SPEC.md first (if prev/ exists, also read its first half), then go workload by workload
and find the ones with the largest gap to SOL.

## Constraint compliance this run
- Current best: (none)
- KernelWiki lookups this round: (none)
- iket / ncu profiling conclusions this round: (none)
- SM100 portability self-check: (none)
"""

JOURNAL_INIT = """# JOURNAL — per-round log

<!-- Append one entry per round: ### Round N (UTC) — one-line conclusion;
     the body covers changes / data / conclusion / next step. -->
"""


class RalphLoopCritic(Flow):
    name = "ralph_loop_critic"

    def run(self, task: TaskHandle) -> None:
        task.ensure_state("STATE.md", STATE_INIT)
        task.ensure_state("JOURNAL.md", JOURNAL_INIT)
        agent = task.agents[0]
        max_infra = int(self.cfg.get("max_infra_streak", DEFAULT_MAX_INFRA_STREAK))
        n = 0
        while task.budget.remaining > self.min_round_secs:
            n += 1
            rt = self.round_timeout(task)
            prompt = task.render("round.md", ROUND=n, AGENT_NAME=agent.name,
                                 AGENT_MODEL=agent.driver.model,
                                 ROUND_HUMAN=util.human_secs(rt))
            task.round(agent, prompt, timeout=rt)
            # No convergence check (see module docstring); idle rounds are only logged
            if task.idle_streak >= self.max_idle:
                task.log(f"{task.idle_streak} consecutive rounds with no changes "
                         "(plus flow does not stop on convergence; continuing)")
            if agent.fail_streak >= max_infra:
                return task.finish("infra_failure")
        task.finish("budget_exhausted")
