"""fix_across_workloads -- fixed-role ring pipeline
(ported from an earlier lite_evolution prototype; a rewrite, not a code copy).

The prototype is a **static three-state ring**: architect -> tuner -> integrator -> back
to architect, looping until the budget runs out. The essence of its scheduling
(rewritten in this framework's paradigm):

  * **Roles are fixed and heterogeneous**, not the homogeneous rotation of flame_chase:
    each ring slot has a different duty and uses a different prompt.
  * **State transitions are unconditional**: when one turn's process exits, the next turn
    starts; no score check, no internal evaluation (the prototype's only feedback was the
    process exit code -> backoff, which TaskHandle.round's APIFAIL backoff already covers).
  * **Only the integrator submits**: in the ring, large_model plays the
    integrator/submitter and is the only one who submits; architect / tuner (small_model)
    iterate with selftest only and hand off via state/, without submitting.

The role-to-agent mapping is decided by agent names in run.yaml: by convention configure
two agents, `large_model` and `small_model`. architect / tuner use small_model,
integrator uses large_model. If the conventional names are missing, fall back to
"last = large_model, first = small_model".
"""

from hiker import util
from hiker.flow import Flow, TaskHandle

# Ring pipeline: (agent role key, duty, prompt template). large_model is the only submitter.
RING = [
    ("small_model", "architect", "architect.md"),
    ("small_model", "tuner", "tuner.md"),
    ("large_model", "integrator", "integrator.md"),
]

STATE_INIT = """# STATE -- pipeline handoff sheet

<!-- The three roles take turns; none can see the others' conversations, only this file.
     Spell everything out. -->

## Current implementation (what it is, and why it is written this way)
(not started yet)

## Best score (filled in by the integrator after submitting)
(none yet)

## Architect's current proposal (overall approach / algorithm to switch to)
(none)

## Tuner's measurements (which parameters/variants are faster, with numbers)
(none)

## Ruled out / dead ends (with reasons)
(none)
"""

JOURNAL_INIT = """# JOURNAL -- pipeline log

<!-- Append at the end of each turn:
     ### Cycle C · <role> -- <agent name> (UTC) -- one-line conclusion -->
"""


class FixAcrossWorkloads(Flow):
    name = "fix_across_workloads"

    def _agent_by_role(self, task: TaskHandle, role_key: str):
        by_name = {a.name: a for a in task.agents}
        if role_key in by_name:
            return by_name[role_key]
        # Fallback: large_model = the last one (usually stronger), small_model = the first
        if role_key == "large_model":
            return task.agents[-1]
        return task.agents[0]

    def run(self, task: TaskHandle) -> None:
        task.ensure_state("STATE.md", STATE_INIT)
        task.ensure_state("JOURNAL.md", JOURNAL_INIT)
        roster = ", ".join(f"{a.name}({a.driver.model})" for a in task.agents)
        task.log(f"fix_across_workloads roster: {roster}; ring: "
                 + " -> ".join(f"{r[1]}[{r[0]}]" for r in RING))

        n = 0
        ring_len = len(RING)
        while task.budget.remaining > self.min_round_secs:
            role_key, duty, template = RING[n % ring_len]
            cycle = n // ring_len + 1
            n += 1
            agent = self._agent_by_role(task, role_key)
            nxt_key, nxt_duty, _ = RING[n % ring_len]
            nxt = self._agent_by_role(task, nxt_key)
            rt = self.round_timeout(task)
            prompt = task.render(
                template,
                CYCLE=cycle, DUTY=duty, AGENT_NAME=agent.name,
                AGENT_MODEL=agent.driver.model, ROSTER=roster,
                NEXT=f"{nxt_duty}[{nxt.name}]",
                ROUND_HUMAN=util.human_secs(rt),
            )
            task.round(agent, prompt,
                       timeout=rt,
                       label=f"cycle={cycle} duty={duty}")

            # Convergence: only a full pass of the pipeline with zero changes means there is
            # really nothing left (saves budget compared with the prototype's "run until the
            # budget runs out", but the bar is a whole cycle, so a single idle turn cannot
            # trigger a false verdict).
            if task.idle_streak >= max(self.max_idle, ring_len):
                task.log(f"{task.idle_streak} consecutive turns with no changes "
                         f"(ring length {ring_len}), converged")
                return task.finish("converged")
            if all(a.fail_streak >= int(self.cfg.get("max_infra_streak", 5))
                   for a in task.agents):
                return task.finish("infra_failure")
        task.finish("budget_exhausted")
