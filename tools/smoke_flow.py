#!/usr/bin/env python3
"""GPU-free smoke test: drive a real TaskHandle with ScriptDriver to run the newer
flows and verify the **scheduling logic** (role rotation / stall-triggered rebase /
convergence), without touching models, GPUs or the broker. Usage:
  python tools/smoke_flow.py [fix_across_workloads|predict_then_calibrate|all]

Each agent uses a different script to control "does this round modify kernel.py":
  modify      -> tree_fingerprint changes -> kind=ok
  don't modify -> kind=idle
This deterministically walks every branch of the flow.
"""
from __future__ import annotations

import pathlib
import sys
import tempfile

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from hiker.flow import build_agents, vcs  # noqa: E402
from hiker.flow.base import TaskHandle  # noqa: E402
from hiker.orchestrator.launcher import load_flow  # noqa: E402

# Two scripts: modify kernel (-> ok) and don't (-> idle); both produce non-empty output
# (otherwise the round is classified apifail)
CHANGE = 'echo "[smoke change] $HIKER_MODEL"; printf "\\n# %s\\n" "$RANDOM" >> kernel.py'
IDLE = 'echo "[smoke idle] $HIKER_MODEL no file changes this round"'


def make_task(tmp: pathlib.Path, agents_specs, defaults, flow_dir, budget=6.0) -> TaskHandle:
    task_dir = tmp
    (task_dir / "task").mkdir(parents=True, exist_ok=True)
    (task_dir / "task" / "SPEC.md").write_text("# smoke spec\nScoring: faster is better.\n")
    (task_dir / "task" / "manifest.json").write_text('{"task_id": "SMOKE/000"}')
    submit = task_dir / "submit"
    submit.mkdir(exist_ok=True)
    (submit / "kernel.py").write_text("# smoke kernel\n")
    (submit / "solution.json").write_text('{"entry": "kernel.py"}')
    vcs.init_repo(submit, msg="seed: smoke")
    agents = build_agents(agents_specs, defaults=defaults)
    return TaskHandle(task_dir, agents=agents, budget_seconds=budget,
                      flow_dir=flow_dir)


def round_lines(task_dir: pathlib.Path):
    log = (task_dir / "logs" / "flow.log").read_text().splitlines()
    return [ln for ln in log if " round " in ln and " done kind=" not in ln]


def smoke_fix_across_workloads() -> bool:
    print("\n==== fix_across_workloads ====")
    with tempfile.TemporaryDirectory() as td:
        tmp = pathlib.Path(td)
        defaults = {"driver": "script", "script": CHANGE}
        specs = [{"name": "small_model", "model": "small"},
                 {"name": "large_model", "model": "large"}]
        flow = load_flow("fix_across_workloads", {
            "min_round_secs": 0.1, "max_round_secs": 5, "max_idle": 3,
            "dir": ROOT / "flows" / "fix_across_workloads"})
        task = make_task(tmp, specs, defaults, flow.flow_dir)
        flow.run(task)
        lines = round_lines(tmp)
        # expected role sequence: small(architect) -> small(tuner) -> large(integrator) -> repeat
        seq = [("small_model" if "agent=small_model" in ln else
                "large_model" if "agent=large_model" in ln else "?") for ln in lines]
        duties = [ln.split("duty=")[1].split()[0] if "duty=" in ln else "?" for ln in lines]
        print(f"  ran {len(lines)} turns; roles of the first 6: {list(zip(duties, seq))[:6]}")
        exp = [("architect", "small_model"), ("tuner", "small_model"),
               ("integrator", "large_model")]
        ok = len(lines) >= 3 and list(zip(duties, seq))[:3] == exp
        print(f"  ring order correct (architect->tuner->integrator; "
              f"first two turns small, third large): {ok}")
        return ok


def smoke_predict_then_calibrate() -> bool:
    print("\n==== predict_then_calibrate ====")
    with tempfile.TemporaryDirectory() as td:
        tmp = pathlib.Path(td)
        # writer never changes anything (creating a stall);
        # the advisor changes on entry (simulating getting unstuck)
        defaults = {"driver": "script"}
        specs = [{"name": "large_model", "model": "large", "script": IDLE},
                 {"name": "small_model", "model": "small", "script": CHANGE}]
        flow = load_flow("predict_then_calibrate", {
            "min_round_secs": 0.1, "max_round_secs": 5, "max_turns": 30,
            "max_rebases": 2, "stall_trigger": 2,
            "dir": ROOT / "flows" / "predict_then_calibrate"})
        task = make_task(tmp, specs, defaults, flow.flow_dir, budget=20.0)
        flow.run(task)
        lines = round_lines(tmp)
        writer_turns = [ln for ln in lines if "agent=large_model" in ln]
        rebases = [ln for ln in lines if "agent=small_model" in ln and "rebase=" in ln]
        print(f"  writer turns {len(writer_turns)}, rebase interventions {len(rebases)} (cap 2)")
        fr = task.flow_result("predict_then_calibrate")
        print(f"  exit_reason={fr['exit_reason']}")
        # should trigger exactly 2 rebases, then converge because rebases are used up
        ok = len(rebases) == 2 and fr["exit_reason"] == "converged"
        print(f"  stall -> rebase (both used) -> converged: {ok}")
        return ok


def main() -> int:
    which = sys.argv[1] if len(sys.argv) > 1 else "all"
    results = {}
    if which in ("fix_across_workloads", "all"):
        results["fix_across_workloads"] = smoke_fix_across_workloads()
    if which in ("predict_then_calibrate", "all"):
        results["predict_then_calibrate"] = smoke_predict_then_calibrate()
    print("\n==== smoke results ====")
    for k, v in results.items():
        print(f"  {k}: {'PASS' if v else 'FAIL'}")
    return 0 if all(results.values()) else 1


if __name__ == "__main__":
    raise SystemExit(main())
