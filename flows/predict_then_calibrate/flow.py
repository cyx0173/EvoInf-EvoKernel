"""predict_then_calibrate -- single-writer turn loop + predict-then-calibrate
(switch agents only on stall)
(ported from an earlier mcts10 prototype; a rewrite, not a code copy).

The prototype is a **single-writer turn loop**: the main model (large_model) rewrites the
solution alone, turn after turn, and at the end of each turn issues a "successor contract"
predicting how the next step will change things; the controller compares the **prediction**
with the solution's **actual digest change**, and only when **the prediction misses / the
contract is invalid / the turn fails** does it spend one of <= 8 small_model "read-only
snapshot rebases" to pull the main model out of the stall; it stops at 48 turns or when
consecutive stalls hit the limit.

The essence of the scheduling, rewritten in this framework's paradigm (no prototype code
carried over):

  * **predict-then-calibrate uses the framework's own digest**: TaskHandle.round already
    compares `tree_fingerprint` of the submit tree before and after, yielding `changed`;
    a turn with `kind==OK and changed` means "the solution really moved as intended",
    otherwise it counts as one **stall** -- this is exactly the observable equivalent of
    the prototype's "prediction vs actual digest", without making the agent write an
    explicit contract.
  * **Spend a rebase only on stall**: when consecutive stalls reach `stall_trigger`, spend
    one small_model rebase (read-only diagnosis + write a new plan into STATE to unstick
    the main model), then reset the stall window.
  * **Two caps**: at most `max_rebases` rebases (default 8); at most `max_turns` turns
    (default 48). Once rebases are used up and stalls hit the limit again, declare
    converged and stop.

Roles: large_model = main writer (the only submitter); small_model = an advisor that only
appears on stalls. Picked by the run.yaml agent names `large_model` / `small_model`; if
missing, fall back (last = large_model, first = small_model).
"""

from hiker import util
from hiker.flow import Flow, TaskHandle

STATE_INIT = """# STATE -- single-writer memory

<!-- The main writer's only memory across turns. Overwrite it at the end of each turn;
     keep it concise and accurate. -->

## Current implementation (what it is, and why)
(not started yet)

## Best score
(none yet)

## Ruled out / dead ends (with reasons)
(none)

## Next-step plan
Read SPEC.md and the task's reference first, and determine what kind of bottleneck it is.
"""

JOURNAL_INIT = """# JOURNAL -- turn log

<!-- Append one entry per turn: ### Turn N -- <agent> (UTC) -- one-line conclusion.
     Record rebases as ### Rebase K. -->
"""


class PredictThenCalibrate(Flow):
    name = "predict_then_calibrate"

    def _agent(self, task: TaskHandle, role_key: str):
        by_name = {a.name: a for a in task.agents}
        if role_key in by_name:
            return by_name[role_key]
        if role_key == "large_model":
            return task.agents[-1]
        return task.agents[0]

    def run(self, task: TaskHandle) -> None:
        task.ensure_state("STATE.md", STATE_INIT)
        task.ensure_state("JOURNAL.md", JOURNAL_INIT)
        writer = self._agent(task, "large_model")
        advisor = self._agent(task, "small_model")

        max_turns = int(self.cfg.get("max_turns", 48))
        max_rebases = int(self.cfg.get("max_rebases", 8))
        # consecutive stalled turns that trigger a rebase
        stall_trigger = int(self.cfg.get("stall_trigger", 4))
        max_infra = int(self.cfg.get("max_infra_streak", 5))
        task.log(f"predict_then_calibrate: writer={writer.name}({writer.driver.model}) "
                 f"advisor={advisor.name}({advisor.driver.model}) "
                 f"max_turns={max_turns} max_rebases={max_rebases} stall_trigger={stall_trigger}")

        turn = 0
        stall_streak = 0
        rebases_used = 0
        while task.budget.remaining > self.min_round_secs and turn < max_turns:
            turn += 1
            stall_hint = ""
            if stall_streak:
                stall_hint = (f"- ⚠️ You have made no substantive progress for "
                              f"**{stall_streak}** consecutive turns; "
                              f"{max(0, stall_trigger - stall_streak)} more and the advisor "
                              f"will step in. "
                              f"This turn, be sure to land one concrete change or "
                              f"explicitly switch direction.")
            rt = self.round_timeout(task)
            prompt = task.render(
                "writer.md", TURN=turn, MAX_TURNS=max_turns,
                AGENT_NAME=writer.name, AGENT_MODEL=writer.driver.model,
                STALL_HINT=stall_hint,
                ROUND_HUMAN=util.human_secs(rt),
            )
            res = task.round(writer, prompt,
                             timeout=rt,
                             label=f"turn={turn}")

            # Calibrate: did the main writer really move the solution this turn
            # (prediction vs actual digest change)
            if res.kind == "ok" and res.changed:
                stall_streak = 0
            else:
                stall_streak += 1
                task.log(f"turn {turn} stalled (kind={res.kind} changed={res.changed}), "
                         f"stall_streak={stall_streak}")
                if stall_streak >= stall_trigger:
                    if rebases_used < max_rebases and task.budget.remaining > self.min_round_secs:
                        rebases_used += 1
                        rrt = self.round_timeout(task)
                        rprompt = task.render(
                            "rebase.md", REBASE=rebases_used, MAX_REBASES=max_rebases,
                            AGENT_NAME=advisor.name, AGENT_MODEL=advisor.driver.model,
                            STALL_STREAK=stall_streak, TURN=turn,
                            ROUND_HUMAN=util.human_secs(rrt),
                        )
                        task.round(advisor, rprompt,
                                   timeout=rrt,
                                   label=f"rebase={rebases_used}")
                        # after the intervention, give the main writer a fresh window
                        stall_streak = 0
                    else:
                        task.log(f"rebases used up ({rebases_used}/{max_rebases}) "
                                 f"and still stalled, converged")
                        return task.finish("converged")

            if writer.fail_streak >= max_infra and advisor.fail_streak >= max_infra:
                return task.finish("infra_failure")

        task.finish("max_turns" if turn >= max_turns else "budget_exhausted")
