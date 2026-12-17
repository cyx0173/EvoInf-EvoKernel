"""live_weave -- two agents writing at the same time (DESIGN §5.3).

Two agents run **concurrently** in **the same workspace**, reading and writing the same
kernel.py, and communicate through code comments. **There is no file-level locking at
all** -- overwriting each other and reading half-written code are part of the experiment.

The only exceptions are two physical constraints (DESIGN §4.3), handled by **backoff and
retry rather than mutual exclusion**, so the agents stay zero-coordination:
  * git commit hitting `.git/index.lock` fails hard -> vcs.py backs off and retries
  * quota increment / ledger append -> a short critical section on the ledger side (the
    lock is on the ledger, not on the workspace)

Start/stop (decision 13.4): both start together; the one that finishes first **does not
trigger wrap-up** -- wrap-up happens only once the later one also finishes. An agent that
exits early is not restarted -- its exit is its conclusion, so the second half may
naturally degrade to a single agent. That is allowed, and recorded in solo_tail_seconds
so it is visible.
"""

import threading
import time

from hiker import util
from hiker.flow import Flow, TaskHandle

NOTES_HINT = """# live_weave: two agents are writing this file at the same time

# Code comments are the way to communicate. Prefix convention:
#   # [<your name>] what I am doing / why I am changing this
#   # [<your name> -> <peer>] a message to the peer
# There is no lock. At any moment you may read half-written code from the peer,
# or be overwritten by it. This is expected.
"""


class LiveWeave(Flow):
    name = "live_weave"

    def run(self, task: TaskHandle) -> None:
        if len(task.agents) < 2:
            task.log("live_weave needs at least 2 agents; only 1 configured, "
                     "degrading to a single-agent loop")

        names = [a.name for a in task.agents]
        finished = {}
        threads = []

        def worker(idx: int) -> None:
            agent = task.agents[idx]
            peers = ", ".join(n for n in names if n != agent.name)
            n = 0
            while task.budget.remaining > self.min_round_secs:
                n += 1
                rt = self.round_timeout(task)
                prompt = task.render(
                    "round.md",
                    ROUND=n, AGENT_NAME=agent.name, AGENT_MODEL=agent.driver.model,
                    PEERS=peers or "(none)", NOTES_HINT=NOTES_HINT,
                    ROUND_HUMAN=util.human_secs(rt),
                )
                task.round(agent, prompt,
                           timeout=rt,
                           label=f"weave:{agent.name}")
                if agent.fail_streak >= int(self.cfg.get("max_infra_streak", 5)):
                    task.log(f"agent={agent.name} consecutive infrastructure failures, "
                             f"exiting early")
                    break
            finished[agent.name] = time.time()
            task.log(f"agent={agent.name} finished ({n} rounds)")

        for i in range(len(task.agents)):
            th = threading.Thread(target=worker, args=(i,), name=f"weave-{names[i]}", daemon=True)
            th.start()
            threads.append(th)

        # Decision 13.4: wait for the **last** one to finish
        for th in threads:
            th.join()

        solo_tail = 0.0
        if len(finished) >= 2:
            times = sorted(finished.values())
            solo_tail = round(times[-1] - times[0], 1)
        task.log(f"all agents finished, solo_tail={solo_tail}s "
                 f"(time during which only one agent was left)")

        infra_dead = all(
            a.fail_streak >= int(self.cfg.get("max_infra_streak", 5)) for a in task.agents
        )
        task.finish("infra_failure" if infra_dead else "budget_exhausted")
        task._solo_tail_seconds = solo_tail  # the launcher puts this into flow_result.json
