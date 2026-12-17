"""Flow SDK (DESIGN §4.2).

**All shared machinery lives here; flow.py only does orchestration** (decision 5):
  spawning agent processes / multi-agent session pool / driver abstraction /
  effort downgrade ladder / failure classification and exponential backoff /
  budget accounting / round logs / state-file IO and size measurement /
  git wrappers (including index.lock backoff-and-retry) / flow_result.json generation.

All that is left to flow.py: how many agents, who goes in what order, how the
prompt is organized, when to stop, whether to run concurrently, and what to persist.
"""

from __future__ import annotations

import abc
import pathlib
import threading
import time
from typing import Any, Dict, List, Optional

from .. import util
from . import vcs
from .budget import (
    APIFAIL,
    IDLE,
    OK,
    TIMEOUT,
    Budget,
    RoundResult,
    backoff_seconds,
    classify,
    degrade_effort,
)
from .drivers import Driver, make as make_driver


class Agent:
    """One agent session: driver + name + its own stats and backoff state."""

    def __init__(self, name: str, driver: Driver, spec: Dict[str, Any]):
        self.name = name
        self.driver = driver
        self.spec = spec
        self.rounds = 0
        self.rounds_ok = 0
        # **Must use the same definition as the top-level field of the same name in
        # `flow_result()`**: count only APIFAIL (model-side failures); timeouts are
        # tracked separately in `rounds_timeout`. Previously this counted "anything
        # not OK and not IDLE" as infra_failures, so the two `infra_failures` in the
        # same JSON meant different things: one plan_bestof_merge report said
        # `infra_failures: 0` at the top level, while the five subs in per_agent
        # summed to 17 -- and all 17 were TIMEOUTs (killed after hitting
        # `max_round_secs: 1800`); the model side never failed once. "The sub is
        # unreliable" and "the sub is too slow" are completely different conclusions,
        # and the reader gets misled directly (flow-critic §1.6 flagged this early on).
        self.infra_failures = 0
        self.rounds_timeout = 0
        self.fail_streak = 0
        # The effort configured in run.yaml. On consecutive APIFAILs round() steps it
        # down one level at a time, and restores this value once things recover --
        # previously a downgrade was never undone: after a gateway outage with 2-4
        # consecutive failures (observed: "Failed to validate API key" for ~20 minutes),
        # the remaining ten-plus hours of that task all ran at low, silently changing
        # the experimental condition, with only a single "effort downgraded" line in flow.log.
        self.base_effort = driver.effort

    def stats(self) -> Dict[str, Any]:
        return {
            "driver": self.driver.name,
            "model": self.driver.model,
            "effort": self.driver.effort,
            "rounds": self.rounds,
            "rounds_ok": self.rounds_ok,
            "infra_failures": self.infra_failures,
            "rounds_timeout": self.rounds_timeout,
        }


class TaskHandle:
    """The entire world a flow sees. It does not know sol-execbench exists,
    nor how scores are computed."""

    def __init__(self, task_dir: pathlib.Path, *, agents: List[Agent], budget_seconds: float,
                 flow_dir: pathlib.Path, log_path: Optional[pathlib.Path] = None):
        self.dir = pathlib.Path(task_dir)
        self.submit_dir = self.dir / "submit"
        self.state_dir = self.dir / "state"
        self.flow_dir = pathlib.Path(flow_dir)
        self.manifest = util.read_json(self.dir / "task" / "manifest.json", {}) or {}
        self.task_id = self.manifest.get("task_id", self.dir.name)
        self.agents = agents
        self.budget = Budget(budget_seconds)
        self.idle_streak = 0
        self.rounds: List[RoundResult] = []
        self._lock = threading.Lock()
        self._exit_reason: Optional[str] = None
        self._log_path = pathlib.Path(log_path or self.dir / "logs" / "flow.log")
        self.state_dir.mkdir(parents=True, exist_ok=True)
        self._log_path.parent.mkdir(parents=True, exist_ok=True)

    # ---- logging ----
    def log(self, msg: str) -> None:
        line = f"[flow {util.now_iso()}] {msg}"
        with self._lock, open(self._log_path, "a") as f:
            f.write(line + "\n")
        print(line, flush=True)

    # ---- text resources ----
    @property
    def spec_text(self) -> str:
        return (self.dir / "task" / "SPEC.md").read_text()

    def render(self, template: str, **vars_) -> str:
        """Render a template from the flow's own prompts/ directory. Placeholders are {{KEY}}."""
        path = self.flow_dir / "prompts" / template
        text = path.read_text()
        base = {
            "TASK_ID": self.task_id,
            "TASK_DIR": str(self.dir),
            "SPEC_PATH": str(self.dir / "task" / "SPEC.md"),
            "SUBMIT_DIR": str(self.submit_dir),
            "STATE_DIR": str(self.state_dir),
            "BUDGET_HUMAN": util.human_secs(self.budget.total),
            "REMAINING_HUMAN": util.human_secs(self.budget.remaining),
            "SUBMIT_STATUS": self.submit_status_text(),
        }
        base.update({k: str(v) for k, v in vars_.items()})
        for k, v in base.items():
            text = text.replace("{{" + k + "}}", v)
        return text

    def submit_status_text(self) -> str:
        from ..orchestrator import ledger
        from ..submit import queue as _q

        rows = ledger.submissions(self.dir)
        policy = self.manifest.get("submit_policy", {})
        best = ledger.best_row(self.dir)
        # Count exactly what `submit/quota.check()` counts, or the agent plans against a
        # different number than the one that will reject it: the seed row is not a
        # submission (it is the run's own starting measurement), and tickets already
        # queued or being evaluated are charged even though no ledger row exists yet.
        used = len([r for r in rows if r.get("ticket") != "seed"])
        inflight = (len(_q.list_pending(self.dir))
                    + len(list(_q.qdir(self.dir, _q.RUNNING).glob("*.json"))))
        lines = [
            f"submitted {used}/{policy.get('max_submissions', 50)} times"
            + (f" (+{inflight} in flight)" if inflight else "")
            + f", min interval {policy.get('min_interval_seconds', 120)}s"
        ]
        if best:
            lines.append(
                f"current best: commit {best.get('commit','')[:8]} "
                f"score_mean={best.get('score_mean')} "
                f"({best.get('n_passed')}/{best.get('n_total')} passed)"
            )
        else:
            lines.append("current best: no successful official evaluation yet")
        for r in rows[-3:]:
            lines.append(
                f"  seq={r.get('seq')} {r.get('commit','')[:8]} score={r.get('score_mean')} "
                f"status={r.get('eval_status')} msg={r.get('msg','')[:40]}"
            )
        return "\n".join(lines)

    # ---- state files: the flow decides what (if anything) to store;
    #      **no size cap** (decision 14) ----
    def state_file(self, name: str) -> pathlib.Path:
        return self.state_dir / name

    def read_state(self, name: str, default: str = "") -> str:
        try:
            return self.state_file(name).read_text()
        except OSError:
            return default

    def ensure_state(self, name: str, initial: str) -> pathlib.Path:
        p = self.state_file(name)
        if not p.exists():
            p.write_text(initial)
        return p

    def state_sizes(self) -> Dict[str, int]:
        return {p.name: p.stat().st_size for p in self.state_dir.glob("*") if p.is_file()}

    # ---- run one round ----
    def round(self, agent: Agent, prompt: str, *, timeout: Optional[float] = None,
              label: str = "") -> RoundResult:
        timeout = min(timeout or self.budget.remaining, self.budget.remaining)
        with self._lock:
            n = len(self.rounds) + 1
        out_path = self.dir / "logs" / f"round-{n:03d}-{agent.name}.log"
        before = vcs.tree_fingerprint(self.submit_dir)
        self.log(
            f"round {n} agent={agent.name} model={agent.driver.model} "
            f"effort={agent.driver.effort} timeout={int(timeout)}s remaining="
            f"{util.human_secs(self.budget.remaining)} {label}"
        )
        run = agent.driver.run(prompt, cwd=self.submit_dir, timeout=timeout, output_path=out_path)
        after = vcs.tree_fingerprint(self.submit_dir)
        changed = before != after
        kind = classify(run.rc, run.output, timed_out=run.timed_out, changed=changed)
        res = RoundResult(
            kind=kind, rc=run.rc, duration_s=run.duration_s, agent=agent.name,
            output_path=run.output_path, tail=run.output[-600:], changed=changed,
        )
        with self._lock:
            self.rounds.append(res)
            agent.rounds += 1
            if kind == OK:
                agent.rounds_ok += 1
                agent.fail_streak = 0
                self.idle_streak = 0
            elif kind == IDLE:
                agent.fail_streak = 0
                self.idle_streak += 1
            else:
                # APIFAIL and TIMEOUT both mean "this turn delivered nothing", so both
                # bump fail_streak (the trigger for backoff and effort downgrade is
                # unchanged); but **count them separately**, don't merge them into one
                # number -- see the comment on infra_failures in Agent.__init__.
                if kind == TIMEOUT:
                    agent.rounds_timeout += 1
                else:
                    agent.infra_failures += 1
                agent.fail_streak += 1
                self.idle_streak = 0
            # An effort downgraded during an outage is restored after one normal turn
            # (OK / IDLE) (see Agent.base_effort)
            restored = None
            if agent.fail_streak == 0 and agent.driver.effort != agent.base_effort:
                restored = agent.driver.effort
                agent.driver.effort = agent.base_effort
        sizes = self.state_sizes()
        self.log(
            f"round {n} done kind={kind} rc={run.rc} {run.duration_s:.0f}s changed={changed} "
            f"state_bytes={sizes} idle_streak={self.idle_streak}"
        )
        if restored is not None:
            self.log(f"agent={agent.name} recovered, effort restored to configured value "
                     f"{restored} -> {agent.base_effort}")
        if kind == APIFAIL:
            wait = backoff_seconds(agent.fail_streak)
            # Consecutive infra failures: back off + downgrade effort;
            # don't burn the whole budget on retries
            if agent.fail_streak >= 2:
                old = agent.driver.effort
                agent.driver.effort = degrade_effort(old)
                if agent.driver.effort != old:
                    self.log(f"agent={agent.name} effort downgraded {old} -> {agent.driver.effort}")
            self.log(f"agent={agent.name} infra failure streak {agent.fail_streak}, "
                     f"backing off {wait:.0f}s")
            time.sleep(min(wait, max(0.0, self.budget.remaining)))
        return res

    # ---- wrap-up ----
    def finish(self, reason: str) -> None:
        self._exit_reason = reason

    def flow_result(self, flow_name: str, extra: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        res = {
            "flow": flow_name,
            "rounds": len(self.rounds),
            "rounds_with_progress": sum(1 for r in self.rounds if r.kind == OK),
            "rounds_idle": sum(1 for r in self.rounds if r.kind == IDLE),
            "infra_failures": sum(1 for r in self.rounds if r.kind == APIFAIL),
            "rounds_timeout": sum(1 for r in self.rounds if r.kind == TIMEOUT),
            "exit_reason": self._exit_reason or "budget_exhausted",
            "wall_secs": round(self.budget.elapsed, 1),
            "state_bytes": self.state_sizes(),
            "per_agent": {a.name: a.stats() for a in self.agents},
            "head": vcs.head(self.submit_dir),
        }
        res.update(extra or {})
        return res


class Flow(abc.ABC):
    name = "flow"

    def __init__(self, cfg: Dict[str, Any], flow_dir: pathlib.Path):
        self.cfg = cfg or {}
        self.flow_dir = pathlib.Path(flow_dir)

    @abc.abstractmethod
    def run(self, task: TaskHandle) -> None:
        ...

    # ---- small helpers for subclasses ----
    # When max_round_secs is not configured, the per-round cap = total budget x this fraction.
    DEFAULT_ROUND_FRACTION = 0.5

    def round_timeout(self, task: "TaskHandle") -> float:
        """Seconds to give the agent this round (all flows should use this; don't min() it again).

        **Default = half of the total budget** (previously a fixed 2700s). Reason:
        when the round cap is decoupled from the total budget, a long-budget run gets
        chopped into dozens of turns, and every turn ends with "KILLed at the
        deadline" -- the agent loses all its context and the next turn has to crawl
        back from STATE.md. Observed: a 24h run configured with 1800s had all three
        turns end as `kind=timeout rc=124`; one of them had already submitted at
        minute 7, and the remaining 22 minutes of analysis simply evaporated. With a
        proportional cap, longer budgets give each turn more room, and the "number of
        turns" knob is handed back to run.yaml as an explicit setting.

        Two full-length serial rounds can consume the entire default budget.
        Shorter rounds allow more turns. Set max_round_secs explicitly when a relay
        needs enough time for more agents.

        The return value is also min()'d with `budget.remaining` -- the last turn may
        not borrow beyond the budget.
        """
        cap = self.cfg.get("max_round_secs")
        cap = float(cap) if cap is not None else task.budget.total * self.DEFAULT_ROUND_FRACTION
        return min(cap, task.budget.remaining)

    @property
    def min_round_secs(self) -> float:
        return float(self.cfg.get("min_round_secs", 300))

    @property
    def max_idle(self) -> int:
        return int(self.cfg.get("max_idle", 3))


def build_agents(specs: List[Dict[str, Any]], *,
                 defaults: Optional[Dict[str, Any]] = None) -> List[Agent]:
    agents: List[Agent] = []
    for i, spec in enumerate(specs or []):
        merged = dict(defaults or {})
        merged.update(spec)
        # Keep name in merged and pass it to the driver (the driver uses it to set
        # HIKER_AGENT, which is what fills the ledger's agent column)
        name = merged.get("name") or f"a{i}"
        merged["name"] = name
        agents.append(Agent(name, make_driver(merged), merged))
    if not agents:
        raise ValueError("flow.agents is empty: the flow section of run.yaml "
                         "must configure at least one agent")
    return agents
