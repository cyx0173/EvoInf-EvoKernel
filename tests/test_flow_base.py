from __future__ import annotations

import pytest

from hiker.flow import base, vcs
from hiker.flow.budget import APIFAIL, IDLE, OK, TIMEOUT


def _task(tmp_path):
    d = tmp_path / "tasks" / "t1"
    (d / "task").mkdir(parents=True)
    (d / "task" / "SPEC.md").write_text("# spec\nmake it fast\n")
    submit = d / "submit"
    submit.mkdir()
    (submit / "kernel.py").write_text("x = 1\n")
    vcs.init_repo(submit, msg="seed")
    return d


def _flow_dir(tmp_path):
    fd = tmp_path / "flowpkg"
    (fd / "prompts").mkdir(parents=True)
    (fd / "prompts" / "round.md").write_text(
        "task={{TASK_ID}} budget={{BUDGET_HUMAN}} extra={{EXTRA}}\n{{SUBMIT_STATUS}}")
    return fd


def _agent(name="large_model", script="echo hi"):
    return base.build_agents(
        [{"name": name, "driver": "script", "model": "M", "script": script}])[0]


def _handle(tmp_path, agents=None, budget=1000.0):
    return base.TaskHandle(
        _task(tmp_path), agents=agents or [_agent()],
        budget_seconds=budget, flow_dir=_flow_dir(tmp_path))


def test_build_agents_names_and_empty():
    ags = base.build_agents([{"driver": "script", "model": "m"},
                             {"name": "small_model", "driver": "script", "model": "m2"}])
    assert ags[0].name == "a0"
    assert ags[1].name == "small_model"
    with pytest.raises(ValueError):
        base.build_agents([])


def test_build_agents_applies_defaults():
    ags = base.build_agents([{"name": "x", "model": "m"}],
                            defaults={"driver": "script", "script": "true"})
    assert ags[0].driver.name == "script"


def test_render_and_spec_text(tmp_path):
    h = _handle(tmp_path)
    assert "make it fast" in h.spec_text
    out = h.render("round.md", EXTRA="Z")
    assert "task=t1" in out
    assert "extra=Z" in out
    assert "no successful official evaluation yet" in out  # submit_status without a best


def test_state_helpers(tmp_path):
    h = _handle(tmp_path)
    p = h.ensure_state("STATE.md", "init")
    assert p.read_text() == "init"
    h.ensure_state("STATE.md", "other")  # existing file is not overwritten
    assert h.read_state("STATE.md") == "init"
    assert h.read_state("missing.md", "d") == "d"
    p.write_text("abcd")
    assert h.state_sizes()["STATE.md"] == 4


def test_round_progress_marks_ok(tmp_path):
    ag = _agent(script='echo hi > new_file.py')
    h = _handle(tmp_path, agents=[ag])
    res = h.round(ag, "go")
    assert res.kind == OK
    assert res.changed is True
    assert ag.rounds == 1 and ag.rounds_ok == 1
    assert h.idle_streak == 0


def test_round_idle_when_no_change(tmp_path):
    ag = _agent(script="echo thinking...")
    h = _handle(tmp_path, agents=[ag])
    res = h.round(ag, "go")
    assert res.kind == IDLE
    assert h.idle_streak == 1


def test_round_apifail_backs_off(tmp_path, monkeypatch):
    slept = []
    monkeypatch.setattr(base.time, "sleep", lambda s: slept.append(s))
    ag = _agent(script="exit 3")
    h = _handle(tmp_path, agents=[ag])
    h.round(ag, "go")  # streak 1
    res = h.round(ag, "go")  # streak 2 -> effort downgraded
    assert res.kind == APIFAIL
    assert ag.fail_streak == 2
    assert ag.infra_failures == 2
    assert slept  # backoff invoked (monkeypatched, no real sleep)


@pytest.mark.parametrize("recover", ['echo hi > new_file.py', "echo thinking..."])
def test_effort_restored_after_recovery(tmp_path, monkeypatch, recover):
    """Downgrading exists only so an outage doesn't burn the budget on retries; after one
    normal turn (OK or IDLE) effort must return to the configured value. Previously it
    never came back, and after one brief gateway outage the rest of the task ran at low."""
    monkeypatch.setattr(base.time, "sleep", lambda s: None)
    ag = base.build_agents([{"name": "deepseek", "driver": "script", "model": "deepseek-flash",
                             "effort": "max", "script": "exit 3"}])[0]
    h = _handle(tmp_path, agents=[ag])
    for _ in range(3):
        assert h.round(ag, "go").kind == APIFAIL
    assert ag.driver.effort == "medium"   # streak 2 -> high, 3 -> medium
    ag.driver.opts["script"] = recover
    assert h.round(ag, "go").kind in (OK, IDLE)
    assert ag.driver.effort == "max"
    assert ag.stats()["effort"] == "max"
    assert "effort restored to configured value medium -> max" in (
        h.dir / "logs" / "flow.log").read_text()


# ---- infra_failures / rounds_timeout: both must match the top-level definition ----

def _timeout_round(h, ag, monkeypatch):
    """Fake a round that "ran to the deadline and got KILLed": no real sleep, the
    driver just returns timed_out=True."""
    from hiker.flow import drivers

    monkeypatch.setattr(
        ag.driver, "run",
        lambda *a, **kw: drivers.DriverRun(
            rc=124, duration_s=1.0, output="", output_path="", timed_out=True),
    )
    monkeypatch.setattr(base.time, "sleep", lambda s: None)
    return h.round(ag, "go")


def test_timeout_is_not_counted_as_infra_failure(tmp_path, monkeypatch):
    """per_agent infra_failures **counts only APIFAIL**, the same definition as the
    top-level field in flow_result(). Timeouts used to be counted too, so one
    plan_bestof_merge report said infra_failures=0 at the top level while the five subs
    in per_agent summed to 17 -- all 17 were TIMEOUTs hitting max_round_secs; the model
    side never failed once. "The sub is unreliable" and "the sub is too slow" are
    opposite conclusions, and the reader gets misled directly."""
    ag = _agent(script="true")
    h = _handle(tmp_path, agents=[ag])
    res = _timeout_round(h, ag, monkeypatch)
    assert res.kind == TIMEOUT
    assert ag.infra_failures == 0, "a timeout is not a model-side failure"
    assert ag.rounds_timeout == 1
    assert ag.fail_streak == 1, (
        "backoff/downgrade trigger unchanged: a timeout still counts as a failure")
    assert ag.stats()["rounds_timeout"] == 1


def test_per_agent_counters_sum_to_top_level(tmp_path, monkeypatch):
    """With a single agent, both levels of counters must be equal field by field --
    exactly the invariant that used to be broken."""
    ag = _agent(script="exit 3")
    h = _handle(tmp_path, agents=[ag])
    monkeypatch.setattr(base.time, "sleep", lambda s: None)
    h.round(ag, "go")                      # APIFAIL
    _timeout_round(h, ag, monkeypatch)     # TIMEOUT
    r = h.flow_result("f")
    assert (r["infra_failures"], r["rounds_timeout"]) == (1, 1)
    per = r["per_agent"]["large_model"]
    assert (per["infra_failures"], per["rounds_timeout"]) == (1, 1)


def test_finish_and_flow_result(tmp_path):
    ag = _agent(script='echo x > f.py')
    h = _handle(tmp_path, agents=[ag])
    h.round(ag, "go")
    h.finish("converged")
    r = h.flow_result("fix_across_workloads", extra={"note": "n"})
    assert r["flow"] == "fix_across_workloads"
    assert r["rounds"] == 1
    assert r["rounds_with_progress"] == 1
    assert r["exit_reason"] == "converged"
    assert r["note"] == "n"
    assert "large_model" in r["per_agent"]
    assert r["head"] is not None


def test_flow_result_default_exit_reason(tmp_path):
    h = _handle(tmp_path)
    assert h.flow_result("f")["exit_reason"] == "budget_exhausted"


def test_agent_stats():
    ag = _agent()
    s = ag.stats()
    assert s["driver"] == "script" and s["model"] == "M"
    assert s["rounds"] == 0


# ---- per-round budget ----

class _Noop(base.Flow):
    name = "noop"

    def run(self, task):
        ...


def test_round_timeout_defaults_to_half_of_budget(tmp_path):
    """Without max_round_secs, the per-round cap = half of the total budget (it used to
    be a fixed 2700s). The main motivation: long-budget runs chopped into dozens of
    turns, each one KILLed at the deadline."""
    task = _handle(tmp_path, budget=7200.0)
    assert _Noop({}, tmp_path).round_timeout(task) == pytest.approx(3600.0)
    assert _Noop({}, tmp_path).DEFAULT_ROUND_FRACTION == 0.5


def test_round_timeout_explicit_config_wins(tmp_path):
    task = _handle(tmp_path, budget=7200.0)
    assert _Noop({"max_round_secs": 1800}, tmp_path).round_timeout(task) == 1800.0


def test_round_timeout_never_exceeds_remaining(tmp_path):
    """The last turn may not borrow beyond the budget: however large the config, it is
    clamped by remaining."""
    task = _handle(tmp_path, budget=100.0)
    assert _Noop({"max_round_secs": 99999}, tmp_path).round_timeout(task) <= 100.0


def test_all_flows_use_round_timeout():
    """Every flow must go through Flow.round_timeout instead of min()-ing on its own --
    separate implementations would let the "per-round cap" definition silently diverge
    between flows, making comparison experiments incomparable."""
    import pathlib

    import hiker
    flows_dir = pathlib.Path(hiker.__file__).resolve().parents[2] / "flows"
    seen = 0
    for f in sorted(flows_dir.rglob("flow.py")):   # recursive: includes ralph_loop_variants/<kind>/
        src = f.read_text()
        assert "self.max_round_secs" not in src, f"{f} still uses the removed max_round_secs"
        if "task.round(" in src or "timeout=" in src:
            assert "self.round_timeout(task)" in src, f"{f} does not use round_timeout"
            seen += 1
    # 18 = 5 top-level: live_weave / fix_across_workloads / predict_then_calibrate /
    #        plan_bestof_merge / goal_cuda
    #      + 2 under flame_chase_variants/: basic / critic
    #      + 11 under ralph_loop_variants/: basic / critic, plus six groups (three
    #        single-language groups + three multi-level lowering `-prompt` groups, whose
    #        flow.py is identical to basic's) + three `-script` groups (stages controlled
    #        by the script).
    #      goal_cuda: the prompt starts with `/goal` and is driven by claude's own Stop hook;
    #        the flow does not judge convergence; the deliverable language is fixed to cuda_cpp.
    #      Remember to +1 when adding a flow; pinning the count prevents some flow's flow.py
    #      from bypassing the check entirely (e.g. by being renamed to dodge the glob).
    assert seen == 18


def test_submit_status_matches_the_quota_the_agent_will_be_judged_by(tmp_path):
    """The prompt's quota line must count what submit/quota.check() counts. It used to
    be len(rows), which includes the run's own seed measurement and ignores tickets
    already queued -- so the agent planned its remaining submissions against a number
    that was wrong in both directions."""
    from hiker.orchestrator import ledger
    from hiker.submit import queue as q

    h = _handle(tmp_path)
    h.manifest["submit_policy"] = {"max_submissions": 12, "min_interval_seconds": 180}

    assert "submitted 0/12" in h.submit_status_text()

    ledger.append_submission(h.dir, {"seq": 0, "ticket": "seed", "commit": "a" * 40,
                                     "eval_status": "ok", "score_mean": 0.5})
    assert "submitted 0/12" in h.submit_status_text(), "the seed row is not a submission"

    ledger.append_submission(h.dir, {"seq": 1, "ticket": "t-1", "commit": "b" * 40,
                                     "eval_status": "ok", "score_mean": 0.6})
    assert "submitted 1/12" in h.submit_status_text()

    q.enqueue(h.dir, {"ticket": "t-2", "commit": "c" * 40})
    out = h.submit_status_text()
    assert "submitted 1/12" in out and "+1 in flight" in out
