"""The two multi-level lowering flows, `-prompt` and `-script`.

- `-prompt`: the time gates are written in the prompt (enter stage 2 / 3 at 2/3 / 1/3 of the task
  budget remaining), and the agent decides;
- `-script`: flow.py enforces stage switches at the same fractions, a round never crosses a stage,
  and every round reconciles the `[stage=...]` prefix.

Hermetic: fake driver + fake clock (each round moves the clock past that round's timeout); no
processes, no GPU / network.
"""
from __future__ import annotations

import importlib.util
import json
import pathlib
import re
import sys

import pytest

from hiker.flow import base, budget as budget_mod, vcs
from hiker.flow.drivers import DriverRun
from hiker.orchestrator import ledger

VARIANTS = pathlib.Path(__file__).resolve().parents[1] / "flows" / "ralph_loop_variants"
GROUPS = {"lower-compiler-tilelang-cuda-ptx": "1-tilelang",
          "lower-rewrite-triton-cuda-ptx": "1-triton",
          "lower-rewrite-cute-cuda-ptx": "1-cute"}


def _load(group):
    path = VARIANTS / f"{group}-script" / "flow.py"
    name = "hiker_flow_test_" + group.replace("-", "_")
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


# ---------------------------------------------------------------- text contract ----

@pytest.mark.parametrize("group", GROUPS)
def test_prompt_variant_uses_proportional_gates(group):
    t = (VARIANTS / f"{group}-prompt" / "prompts" / "round.md").read_text()
    assert "remaining time is **≤ 2/3 of the total budget** you must already be in stage 2" in t
    assert "**≤ 1/3 of the total budget** you must already be in stage 3" in t
    assert "≤ 8h" not in t and "≤ 4h" not in t, "the old absolute-duration gates are back"


@pytest.mark.parametrize("group", GROUPS)
def test_script_variant_prompt_defers_to_scheduler(group):
    t = (VARIANTS / f"{group}-script" / "prompts" / "round.md").read_text()
    for needle in ("{{STAGE_BLOCK}}", "{{GATES_HUMAN}}",
                   "decided and enforced by the scheduler script",
                   "## Current stage (set by the scheduler)",
                   "(a) This stage already has at least one official submission", "≥ 0.02"):
        assert needle in t, f"{group}-script prompt is missing {needle!r}"
    # Wording where the agent times itself / decides the switch itself must not remain in the
    # script version, or the two rules conflict; nor may the agent be told "idling pushes you to
    # the next stage" (that hands the switch decision back to it through the back door)
    for bad in ("date -u", "{{MAX_IDLE}}", "enforced by absolute time", "2/3", "1/3"):
        assert bad not in t, f"{group}-script prompt still contains {bad!r}"


def _strip_stage_control(text: str, *, script: bool) -> list:
    """Remove the three places where the two prompt versions are **allowed to differ**: the "When to
    switch" rule block, the last line of the STATE observation section, and the script version's
    "Current stage (set by the scheduler)" section. Everything else must be byte-identical."""
    lines = text.splitlines()
    i = next(n for n, ln in enumerate(lines) if ln.startswith("- **When to switch"))
    if script:   # rule block = this top-level bullet and its indented sub-items
        j = next(n for n in range(i + 1, len(lines)) if lines[n].startswith("- **"))
    else:        # rule block = from "When to switch" through the "Noise" bullet (inclusive)
        j = next(n for n in range(i, len(lines)) if lines[n].startswith("- **Noise**")) + 1
    lines = [*lines[:i], "<stage-switch rules>", *lines[j:]]
    lines = [ln for ln in lines
             if not ln.startswith(("- Stage-switch decision:", "- Stage reconciliation:"))]
    if script:
        k = lines.index("## Current stage (set by the scheduler)")
        assert lines[k + 1] == "" and lines[k + 2] == "{{STAGE_BLOCK}}" and lines[k + 3] == ""
        lines = lines[:k] + lines[k + 4:]
    return lines


@pytest.mark.parametrize("group", GROUPS)
def test_prompt_and_script_differ_only_in_stage_control(group):
    """The two prompt versions must be byte-identical apart from the stage-switch mechanism,
    otherwise a -prompt vs -script score difference cannot be attributed."""
    a = (VARIANTS / f"{group}-prompt" / "prompts" / "round.md").read_text()
    b = (VARIANTS / f"{group}-script" / "prompts" / "round.md").read_text()
    assert _strip_stage_control(a, script=False) == _strip_stage_control(b, script=True)


@pytest.mark.parametrize("group,s1", GROUPS.items())
def test_script_stages_json_matches_prompt(group, s1):
    labels = json.loads((VARIANTS / f"{group}-script" / "stages.json").read_text())["labels"]
    assert labels == [s1, "2-cuda", "3-ptx"]
    t = (VARIANTS / f"{group}-script" / "prompts" / "round.md").read_text()
    for lab in labels:
        assert f"`{lab}`" in t, f"{lab} missing from the prompt's stage table"


def test_script_flow_py_identical_across_groups():
    srcs = {g: (VARIANTS / f"{g}-script" / "flow.py").read_text() for g in GROUPS}
    assert len(set(srcs.values())) == 1, (
        "the three -script flow.py files must be byte-identical (differences go in stages.json)")


def test_variants_do_not_pin_a_local_gpu_model():
    for p in VARIANTS.glob("*/prompts/round.md"):
        t = p.read_text()
        assert not re.search(r"sm_?103|(?<![a-z0-9])[abh]\d{3}(?!\d)", t, re.I), p


# ---------------------------------------------------------------- pure functions ----

def test_stage_ends_and_gates():
    m = _load("lower-compiler-tilelang-cuda-ptx")
    assert m.stage_ends(900.0, m.DEFAULT_STAGE_GATES) == pytest.approx([300.0, 600.0, 900.0])
    assert m.stage_ends(1000.0, (0.5, 0.25)) == pytest.approx([500.0, 750.0, 1000.0])
    for bad in ((0.3, 0.6), (1.0, 0.5), (0.5, 0.0), (0.5, 0.5)):
        with pytest.raises(ValueError):
            m.stage_ends(100.0, bad)


def test_msg_stage_and_stage_at():
    m = _load("lower-compiler-tilelang-cuda-ptx")
    assert m.msg_stage("[stage=2-cuda] lowered as-is") == "2-cuda"
    assert m.msg_stage("  [stage=1-tilelang] x") == "1-tilelang"
    assert m.msg_stage("seed (reference-derived baseline)") is None
    assert m.msg_stage(None) is None
    assert m.stage_at([0.0, 100.0, 200.0], 50.0) == 0
    assert m.stage_at([0.0, 100.0, 200.0], 100.0) == 1
    assert m.stage_at([0.0, 100.0, 200.0], 999.0) == 2
    assert m.stage_at([0.0, 100.0], None) == 1          # missing ts_submit counts as current stage
    import datetime as D
    want = D.datetime(2026, 11, 8, tzinfo=D.timezone.utc).timestamp()
    assert m._epoch("2026-11-08T00:00:00Z") == pytest.approx(want)
    assert m._epoch("") is None and m._epoch(None) is None


# ---------------------------------------------------------------- scheduling behavior ----

class _Clock:
    def __init__(self, t=1_800_000_000.0):
        self.t = t

    def time(self):
        return self.t


def _iso(t):
    import datetime as D
    return D.datetime.fromtimestamp(t, D.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


class _FakeDriver:
    """Moves the clock past each round's timeout. plan(n) decides the round: whether to change the
    workspace (change), whether it times out (timeout), which submissions to append to the ledger
    (submit: [(msg, seconds since round start, score)]), which tickets to put in the queue (queue),
    and what to write to JOURNAL (journal)."""

    name, model = "fake", "fake-model"

    def __init__(self, clock, task_dir, plan):
        self.clock, self.task_dir, self.plan = clock, task_dir, plan
        self.effort = None
        self.calls = []

    def run(self, prompt, *, cwd, timeout, output_path):
        n = len(self.calls)
        self.calls.append({"prompt": prompt, "timeout": timeout})
        step = self.plan(n) if self.plan else {}
        if step.get("change", True):
            (pathlib.Path(cwd) / "kernel.py").write_text(f"x = {n + 1}\n")
        for msg, dt, *score in step.get("submit", []):
            ledger.append_submission(self.task_dir, {
                "seq": len(ledger.submissions(self.task_dir)), "ticket": f"t-{n}",
                "agent": "a", "commit": f"c{n:07d}", "msg": msg, "eval_status": "ok",
                "score_mean": score[0] if score else 0.5, "n_passed": 1, "n_total": 1,
                "ts_submit": _iso(self.clock.t + dt)})
        for msg in step.get("queue", []):
            qd = self.task_dir / "queue" / "pending"
            qd.mkdir(parents=True, exist_ok=True)
            (qd / f"t-q{n}.json").write_text(json.dumps(
                {"msg": msg, "enqueued_at": _iso(self.clock.t + 1)}))
        if "journal" in step:
            j = self.task_dir / "state" / "JOURNAL.md"
            j.write_text(j.read_text() + step["journal"])
        self.clock.t += timeout
        return DriverRun(rc=0, duration_s=timeout, output="done", output_path=str(output_path),
                         timed_out=bool(step.get("timeout")))


def _setup(tmp_path, monkeypatch, *, seed_score=0.2, extra_rows=()):
    clock = _Clock()
    monkeypatch.setattr(budget_mod, "time", clock)
    d = tmp_path / "tasks" / "t1"
    (d / "task").mkdir(parents=True)
    (d / "task" / "SPEC.md").write_text("# spec\n")
    (d / "submit").mkdir()
    (d / "submit" / "kernel.py").write_text("x = 0\n")
    vcs.init_repo(d / "submit", msg="seed")
    ledger.append_submission(d, {"seq": 0, "ticket": "seed", "agent": "seed", "commit": "s",
                                 "msg": "seed (reference-derived baseline)",
                                 "eval_status": "ok", "score_mean": seed_score})
    for i, msg in enumerate(extra_rows, 1):
        ledger.append_submission(d, {"seq": i, "ticket": f"old-{i}", "agent": "a",
                                     "commit": f"old{i}", "msg": msg, "eval_status": "ok",
                                     "score_mean": 0.3, "ts_submit": _iso(clock.t - 100)})
    return clock, d


def _run(tmp_path, monkeypatch, group, *, total=900.0, cfg=None, plan=None, prep=None,
         mod_patch=None, **setup):
    clock, d = _setup(tmp_path, monkeypatch, **setup)
    if prep:
        prep(d)
    drv = _FakeDriver(clock, d, plan)
    agent = base.Agent("a", drv, {})
    task = base.TaskHandle(d, agents=[agent], budget_seconds=total,
                           flow_dir=VARIANTS / f"{group}-script")
    m = _load(group)
    if mod_patch:
        mod_patch(monkeypatch, m)
    flow = m.RalphLoopStaged({"min_round_secs": 10, "max_infra_streak": 5, **(cfg or {})},
                             VARIANTS / f"{group}-script")
    flow.run(task)
    stages = json.loads((d / "logs" / "stages.json").read_text())
    return drv, task, stages


def _block(prompt):
    """Extract the section of the prompt set by the scheduler script."""
    a = prompt.index("## Current stage (set by the scheduler)")
    return prompt[a:prompt.index("## Budget for this round", a)]


@pytest.mark.parametrize("group,s1", GROUPS.items())
def test_rounds_never_cross_stage_boundaries(tmp_path, monkeypatch, group, s1):
    drv, task, stages = _run(tmp_path, monkeypatch, group, total=900.0)
    # default per-round cap = half the budget (450s), clamped by stage deadlines (300s each)
    # -> exactly one round per stage
    assert [c["timeout"] for c in drv.calls] == pytest.approx([300.0, 300.0, 300.0])
    labs = [s1, "2-cuda", "3-ptx"]
    for c, lab in zip(drv.calls, labs):
        assert f"**Current stage: `{lab}`" in c["prompt"]
        assert f"[stage={lab}]" in c["prompt"]
        assert "{{" not in c["prompt"], "unrendered placeholder"
        assert ("remaining time drops to 67% of the total budget, "
                "and stage 3 when it drops to 33%") in c["prompt"]
    assert "first round after entering" not in _block(drv.calls[0]["prompt"])  # no as-is in stage 1
    assert "first round after entering `2-cuda`" in _block(drv.calls[1]["prompt"])
    assert "first round after entering `3-ptx`" in _block(drv.calls[2]["prompt"])
    assert [h["stage"] for h in stages["history"]] == labs
    assert [h["reason"] for h in stages["history"]] == ["start", "time gate", "time gate"]
    assert stages["current"] == "3-ptx" and len(stages["deadlines_utc"]) == 3
    assert task.flow_extra["stages"]["current"] == "3-ptx"          # goes into flow_result.json
    assert task._exit_reason == "budget_exhausted"


def test_first_round_of_stage_names_previous_best_commit(tmp_path, monkeypatch):
    def plan(n):
        if n == 0:
            return {"submit": [("[stage=1-tilelang] v1", 10, 0.40),
                               ("[stage=1-tilelang] v2", 20, 0.55)]}
        return {}
    drv, _, stages = _run(tmp_path, monkeypatch, "lower-compiler-tilelang-cuda-ptx", plan=plan)
    blk = _block(drv.calls[1]["prompt"])
    assert "commit `c0000000` (official 0.5500)" in blk
    assert stages["history"][1]["entry_score"] == pytest.approx(0.55)   # entry = BEST on entering
    # nothing submitted in stage 2
    assert ("the previous stage has no successful official submission"
            in _block(drv.calls[2]["prompt"]))


def test_previous_best_ignores_mislabeled_submissions(tmp_path, monkeypatch):
    """Caught by a mechanism smoke test: a mislabeled `[stage=2-cuda]` ticket submitted in stage 1
    must not be handed to stage 3 as "stage 2's best"."""
    def plan(n):
        return {0: {"submit": [("[stage=2-cuda] wrong prefix in stage 1", 10, 0.60)]},
                1: {"submit": [("[stage=2-cuda] lowered as-is", 10, 0.40)]}}.get(n, {})
    drv, _, _ = _run(tmp_path, monkeypatch, "lower-compiler-tilelang-cuda-ptx", plan=plan)
    blk = _block(drv.calls[2]["prompt"])
    assert "commit `c0000001` (official 0.4000)" in blk and "c0000000" not in blk


def test_reconciliation_flags_wrong_stage_prefix(tmp_path, monkeypatch):
    def plan(n):
        if n == 0:   # stage-2 work submitted already in stage 1 -> called out next round
            return {"submit": [("[stage=2-cuda] sneaky early lowering", 10)]}
        if n == 1:   # correct row submitted at the end of stage 1, landing in stage 2's 1st round
            #          -> must not be flagged
            return {"submit": [("[stage=1-tilelang] last tweak", 140)]}
        return {}
    drv, task, _ = _run(tmp_path, monkeypatch, "lower-compiler-tilelang-cuda-ptx",
                        total=900.0, cfg={"max_round_secs": 150}, plan=plan)
    assert [c["timeout"] for c in drv.calls] == pytest.approx([150.0] * 6)
    assert ("`[stage=2-cuda]`, but the scheduled stage at submission time was `1-tilelang`"
            in _block(drv.calls[1]["prompt"]))
    # stage is assigned by submission time, so no false alarm
    assert "Reconciliation mismatch" not in _block(drv.calls[2]["prompt"])
    assert "This stage has no as-is submission yet" in _block(drv.calls[3]["prompt"])
    log = (task.dir / "logs" / "flow.log").read_text()
    assert log.count("Stage reconciliation mismatch") == 1
    assert "dispatch stage=2-cuda" in log        # what each round got is greppable in flow.log


def test_as_is_reminder_rules(tmp_path, monkeypatch):
    def plan(n):
        return {4: {"submit": [("[stage=2-cuda] lowered as-is", 5)]},   # stage 2 round 1: landed
                8: {"queue": ["[stage=3-ptx] lowered as-is"]}}.get(n, {})  # stage 3 round 1: queued
    drv, _, _ = _run(tmp_path, monkeypatch, "lower-compiler-tilelang-cuda-ptx", total=1200.0,
                     cfg={"max_round_secs": 100}, plan=plan)
    blocks = [_block(c["prompt"]) for c in drv.calls]
    # 4 rounds per stage: 0-3 / 4-7 / 8-11
    assert not any("no as-is submission yet" in b for b in blocks[0:4])
    assert not any("no as-is submission yet" in b for b in blocks[5:8])   # already landed
    assert "no as-is submission yet" not in blocks[9]                     # queued tickets count
    # the substring "as-is" is not the same as the as-is observation point
    m = _load("lower-compiler-tilelang-cuda-ptx")
    assert m.is_as_is("[stage=2-cuda] lowered as-is") and m.is_as_is("[stage=3-ptx] rewrite  as-is")
    assert not m.is_as_is("[stage=2-cuda] fixes regression vs triton as-is")
    assert not m.is_as_is("[stage=2-cuda] rewrite as-is FAILED: nan")


def test_as_is_reminder_capped_and_failed_declaration(tmp_path, monkeypatch):
    drv, _, _ = _run(tmp_path, monkeypatch, "lower-rewrite-cute-cuda-ptx", total=1500.0,
                     cfg={"max_round_secs": 100, "as_is_reminders": 2},
                     plan=lambda n: {"journal": "\n[stage=3-ptx] as-is FAILED: ptxas\n"}
                     if n == 10 else {})
    blocks = [_block(c["prompt"]) for c in drv.calls]
    stage2 = blocks[5:10]                                            # 5 rounds per stage
    assert sum("no as-is submission yet" in b for b in stage2[1:]) == 2   # at most two reminders
    # no more nagging after JOURNAL declares FAILED
    assert not any("no as-is submission yet" in b for b in blocks[11:])


def test_condition_a_plateau_advances_early(tmp_path, monkeypatch):
    scores = {0: 0.32, 1: 0.30, 2: 0.31}          # entry 0.20: +0.12, then no gain twice
    drv, _, stages = _run(
        tmp_path, monkeypatch, "lower-rewrite-triton-cuda-ptx", total=3000.0,
        cfg={"max_round_secs": 100},
        plan=lambda n: ({"submit": [(f"[stage=1-triton] v{n}", 5, scores[n])]}
                        if n in scores else {}))
    assert stages["history"][1]["stage"] == "2-cuda"
    assert stages["history"][1]["reason"].startswith("condition (a)")
    # stage 2 already in round 4 (the gate is at 1000s)
    assert "**Current stage: `2-cuda`" in drv.calls[3]["prompt"]
    m = _load("lower-rewrite-triton-cuda-ptx")
    assert m.plateaued(0.2, [0.32, 0.30, 0.31])
    assert not m.plateaued(0.2, [0.30, 0.32, 0.31])                  # second-to-last still rose
    assert not m.plateaued(0.2, [0.30, 0.31, 0.33])                  # still rising
    assert not m.plateaued(0.2, [0.21, 0.215, 0.21])                 # not 0.02 above entry
    assert not m.plateaued(0.2, [0.30, 0.29])                        # fewer than three


def test_idle_streak_converges_like_ralph_loop(tmp_path, monkeypatch):
    drv, task, stages = _run(tmp_path, monkeypatch, "lower-rewrite-cute-cuda-ptx", total=900.0,
                             cfg={"max_round_secs": 50, "max_idle": 2},
                             plan=lambda n: {"change": False})
    assert len(drv.calls) == 2 and task._exit_reason == "converged"
    assert [h["reason"] for h in stages["history"]] == ["start"]     # idling no longer advances


def test_stage_cut_timeout_not_counted_as_infra_failure(tmp_path, monkeypatch):
    drv, task, _ = _run(tmp_path, monkeypatch, "lower-compiler-tilelang-cuda-ptx", total=900.0,
                        cfg={"max_infra_streak": 2}, plan=lambda n: {"timeout": True})
    assert len(drv.calls) == 3 and task._exit_reason == "budget_exhausted"
    assert task.agents[0].fail_streak == 1     # only the final stage's kill (budget end) counts


def test_resume_continues_highest_stage_seen_in_ledger(tmp_path, monkeypatch):
    drv, _, stages = _run(tmp_path, monkeypatch, "lower-compiler-tilelang-cuda-ptx", total=900.0,
                          extra_rows=["[stage=1-tilelang] a", "[stage=2-cuda] lowered as-is"])
    assert stages["history"][0]["stage"] == "2-cuda"
    assert stages["history"][0]["reason"].startswith("resume")
    assert "**Current stage: `2-cuda`" in drv.calls[0]["prompt"]
    blk = _block(drv.calls[0]["prompt"])
    # this stage already has rows (including as-is)
    assert "first round after entering" not in blk and "no as-is submission yet" not in blk
    assert drv.calls[0]["timeout"] == pytest.approx(450.0)   # stage 2 still ends at 600s; cap 450


def test_custom_stage_gates_from_cfg(tmp_path, monkeypatch):
    drv, _, _ = _run(tmp_path, monkeypatch, "lower-rewrite-triton-cuda-ptx", total=1000.0,
                     cfg={"stage_gates": [0.5, 0.25]})
    assert [c["timeout"] for c in drv.calls] == pytest.approx([500.0, 250.0, 250.0])
    assert ("drops to 50% of the total budget, and stage 3 when it drops to 25%"
            in drv.calls[0]["prompt"])


def test_short_stage_tail_is_skipped(tmp_path, monkeypatch):
    drv, _, stages = _run(tmp_path, monkeypatch, "lower-compiler-tilelang-cuda-ptx", total=900.0,
                          cfg={"max_round_secs": 295, "min_round_secs": 10})
    assert drv.calls[0]["timeout"] == pytest.approx(295.0)
    # 5s left < 10s: no further stage-1 round
    assert "**Current stage: `2-cuda`" in drv.calls[1]["prompt"]
    assert stages["history"][1]["reason"] == "time gate"


# ---------------------------------------------------------------- fork experiment ----

def test_entry_score_rebuilds_stage_entry():
    m = _load("lower-compiler-tilelang-cuda-ptx")
    rows = [{"msg": "seed (reference-derived baseline)", "eval_status": "ok", "score_mean": "0.2"},
            {"msg": "[stage=1-tilelang] a", "eval_status": "ok", "score_mean": "0.30"},
            {"msg": "[stage=1-tilelang] b", "eval_status": "ok", "score_mean": "0.35"},
            {"msg": "[stage=1-tilelang] c", "eval_status": "error", "score_mean": "0.9"},
            {"msg": "[stage=2-cuda] lowered as-is", "eval_status": "ok", "score_mean": "0.5"}]
    labels = ["1-tilelang", "2-cuda", "3-ptx"]
    assert m.entry_score(rows, labels, 0) == pytest.approx(0.2)
    assert m.entry_score(rows, labels, 1) == pytest.approx(0.35)   # error rows do not count
    assert m.entry_score(rows, labels, 2) == pytest.approx(0.5)
    assert m.entry_score([], labels, 1) == 0.0


def test_checkpoint_on_advance_snapshots_workspace(tmp_path, monkeypatch):
    def prep(d):
        (d / "work").mkdir()
        (d / "work" / "probe.py").write_text(f"OUT = '{d}/work/out.txt'\n")
        (d / "work" / "big.ncu-rep").write_text("x" * 10)
        (d / "work" / "huge.bin").write_bytes(b"0" * (128 << 10))
        (d / "queue" / "pending").mkdir(parents=True)
        (d / "queue" / "pending" / "t-9.json").write_text("{}")
        (d / "meta.json").write_text("{}")

    def small_cap(mp, m):
        mp.setattr(m, "CKPT_MAX_FILE_BYTES", 64 << 10)   # larger than git's sample hooks

    _, task, stages = _run(tmp_path, monkeypatch, "lower-compiler-tilelang-cuda-ptx",
                           total=900.0, prep=prep, mod_patch=small_cap,
                           cfg={"checkpoint_on_advance": True, "checkpoint_drain_secs": 0})
    root = task.dir / "logs" / "checkpoints"
    names = sorted(p.name for p in root.iterdir())
    assert names == ["01-1-tilelang-to-2-cuda", "02-2-cuda-to-3-ptx"]   # no leftover .tmp
    assert stages["checkpoints"] == names
    for name, kernel, nxt, left in [(names[0], "x = 1\n", 2, 600.0),
                                    (names[1], "x = 2\n", 3, 300.0)]:
        meta = json.loads((root / name / "meta.json").read_text())
        assert meta["next_round"] == nxt and meta["round_offset"] == nxt - 1
        assert meta["remaining_s"] == pytest.approx(left)
        assert meta["budget_total_s"] == pytest.approx(900.0)
        assert meta["skipped"] == ["work/huge.bin"]
        snap = root / name / "task"
        # checkpoint = the workspace before A's next round (the fake driver sets kernel.py to
        # x = <round number> each round)
        assert (snap / "submit" / "kernel.py").read_text() == kernel
        assert (snap / "submit" / ".git").is_dir()
        assert (snap / "state" / "STATE.md").exists()
        assert (snap / "ledger" / "submissions.csv").exists()
        assert (snap / "work" / "probe.py").exists()
        for gone in ("work/big.ncu-rep", "work/huge.bin", "queue", "logs", "meta.json"):
            assert not (snap / gone).exists(), gone
    assert meta["from_stage"] == "2-cuda" and meta["to_stage"] == "3-ptx"
    assert meta["head"] and len(meta["head"]) == 40


def test_lock_stage_never_advances_and_says_so(tmp_path, monkeypatch):
    cfg = {"lock_stage": "1-tilelang", "round_offset": 3, "budget_total_secs": 43200,
           "max_round_secs": 300, "checkpoint_on_advance": True,
           "fork_of": {"run": "A-run", "checkpoint": "01-1-tilelang-to-2-cuda"}}
    drv, task, stages = _run(tmp_path, monkeypatch, "lower-compiler-tilelang-cuda-ptx",
                             total=900.0, cfg=cfg)
    assert [c["timeout"] for c in drv.calls] == pytest.approx([300.0, 300.0, 300.0])
    for i, c in enumerate(drv.calls):
        p = c["prompt"]
        assert f"This is round **{4 + i}**" in p                     # round numbers continue A's
        assert "total budget 12h0m" in p                             # total budget shown as A's
        assert "this run stays in this stage throughout" in p and "`2-cuda` / `3-ptx`" in p
        # rule (b)'s gate text
        assert "not applicable to this run: it stays in `1-tilelang` throughout" in p
        assert "entering `2-cuda`" not in p and "{{" not in p
    assert stages["lock_stage"] == "1-tilelang" and stages["round_offset"] == 3
    assert stages["fork_of"]["run"] == "A-run"
    assert [h["stage"] for h in stages["history"]] == ["1-tilelang"]
    assert stages["checkpoints"] == [] and len(stages["deadlines_utc"]) == 1
    assert not (task.dir / "logs" / "checkpoints").exists()
    assert task._exit_reason == "budget_exhausted"


def test_lock_stage_2_reuses_prefork_rows_for_as_is(tmp_path, monkeypatch):
    drv, _, _ = _run(tmp_path, monkeypatch, "lower-compiler-tilelang-cuda-ptx", total=900.0,
                     cfg={"lock_stage": "2-cuda", "max_round_secs": 300},
                     extra_rows=["[stage=1-tilelang] a", "[stage=2-cuda] lowered as-is"],
                     plan=lambda n: {"submit": [("[stage=3-ptx] jumped ahead", 5)]}
                     if n == 0 else {})
    blocks = [_block(c["prompt"]) for c in drv.calls]
    assert all("first round after entering" not in b and "no as-is submission yet" not in b
               for b in blocks)
    assert "**Current stage: `2-cuda` (this run stays in this stage throughout" in blocks[0]
    # a locked stage is reconciled all the same
    assert "`[stage=3-ptx]`, but the scheduled stage at submission time was `2-cuda`" in blocks[1]


def test_lock_stage_2_without_as_is_is_reminded_twice(tmp_path, monkeypatch):
    drv, _, _ = _run(tmp_path, monkeypatch, "lower-compiler-tilelang-cuda-ptx", total=1200.0,
                     cfg={"lock_stage": "2-cuda", "max_round_secs": 300},
                     extra_rows=["[stage=1-tilelang] a", "[stage=2-cuda] tweak"])
    blocks = [_block(c["prompt"]) for c in drv.calls]
    assert [("no as-is submission yet" in b) for b in blocks] == [True, True, False, False]


def test_lock_stage_rejects_unknown_label(tmp_path, monkeypatch):
    with pytest.raises(ValueError, match="lock_stage"):
        _run(tmp_path, monkeypatch, "lower-compiler-tilelang-cuda-ptx",
             cfg={"lock_stage": "2-triton"})


def test_checkpoint_survives_copy_errors(tmp_path, monkeypatch):
    import os

    def prep(d):
        (d / "work").mkdir()
        os.mkfifo(d / "work" / "pipe")                        # copytree cannot copy named pipes
        (d / "work" / "ok.py").write_text("x\n")

    _, task, stages = _run(tmp_path, monkeypatch, "lower-compiler-tilelang-cuda-ptx",
                           total=900.0, cfg={"checkpoint_on_advance": True}, prep=prep)
    assert task._exit_reason == "budget_exhausted"
    assert stages["checkpoints"] == ["01-1-tilelang-to-2-cuda", "02-2-cuda-to-3-ptx"]
    ck = task.dir / "logs" / "checkpoints" / stages["checkpoints"][0]
    meta = json.loads((ck / "meta.json").read_text())
    assert len(meta["copy_errors"]) == 1 and "pipe" in meta["copy_errors"][0]
    assert (ck / "task" / "work" / "ok.py").exists()          # everything else is copied
    assert "1 file(s) failed to copy" in (task.dir / "logs" / "flow.log").read_text()


def test_checkpoint_failure_never_kills_the_run(tmp_path, monkeypatch):
    def broken(mp, m):
        def boom(*_a, **_k):
            raise RuntimeError("disk full")
        mp.setattr(m, "snapshot_task", boom)

    drv, task, stages = _run(tmp_path, monkeypatch, "lower-compiler-tilelang-cuda-ptx",
                             total=900.0, cfg={"checkpoint_on_advance": True},
                             mod_patch=broken)
    assert task._exit_reason == "budget_exhausted" and len(drv.calls) == 3
    assert [h["stage"] for h in stages["history"]] == ["1-tilelang", "2-cuda", "3-ptx"]
    assert stages["checkpoints"] == []
    log = (task.dir / "logs" / "flow.log").read_text()
    assert log.count("failed (this run switches stages and continues") == 2 and "disk full" in log
    root = task.dir / "logs" / "checkpoints"
    assert not any(p.suffix != ".tmp" for p in root.iterdir())  # no checkpoint was completed


def test_checkpoint_waits_for_inflight_submissions(tmp_path, monkeypatch):
    import threading

    def prep(d):
        (d / "queue" / "pending").mkdir(parents=True, exist_ok=True)
        (d / "queue" / "pending" / "t-9.json").write_text("{}")

    def land_later(d):
        import time
        time.sleep(0.3)
        (d / "queue" / "pending" / "t-9.json").unlink()

    clock, d = _setup(tmp_path, monkeypatch)
    prep(d)
    m = _load("lower-compiler-tilelang-cuda-ptx")
    assert m.inflight(d) == 1
    threading.Thread(target=land_later, args=(d,), daemon=True).start()
    drv = _FakeDriver(clock, d, None)
    task = base.TaskHandle(d, agents=[base.Agent("a", drv, {})], budget_seconds=900.0,
                           flow_dir=VARIANTS / "lower-compiler-tilelang-cuda-ptx-script")
    m.RalphLoopStaged({"min_round_secs": 10, "checkpoint_on_advance": True,
                       "checkpoint_drain_poll": 0.05, "checkpoint_drain_secs": 5},
                      VARIANTS / "lower-compiler-tilelang-cuda-ptx-script").run(task)
    meta = json.loads((d / "logs" / "checkpoints" / "01-1-tilelang-to-2-cuda" / "meta.json")
                      .read_text())
    assert 0.2 <= meta["drain_wait_s"] < 5 and meta["inflight_left"] == 0
    assert "waiting for in-flight submissions to land" in (d / "logs" / "flow.log").read_text()


def test_checkpoint_drain_gives_up_after_limit(tmp_path, monkeypatch):
    def prep(d):
        (d / "outbox" / "submit").mkdir(parents=True, exist_ok=True)
        (d / "outbox" / "submit" / "x.claimed").write_text("{}")

    _, task, stages = _run(tmp_path, monkeypatch, "lower-compiler-tilelang-cuda-ptx",
                           total=900.0, prep=prep,
                           cfg={"checkpoint_on_advance": True, "checkpoint_drain_poll": 0.01,
                                "checkpoint_drain_secs": 0.05})
    meta = json.loads((task.dir / "logs" / "checkpoints" / stages["checkpoints"][0]
                       / "meta.json").read_text())
    assert meta["inflight_left"] == 1
    assert "1 still not landed" in (task.dir / "logs" / "flow.log").read_text()


def test_resume_anchors_schedule_to_budget_total(tmp_path, monkeypatch):
    """Resuming midway: budget = what remains of the original plan (600s / 900s); the stage table
    is laid out on 900s then shifted by 300s -- stage 1's gate has passed, so the run switches to
    stage 2 at start (writing a checkpoint), and the stage 2 / 3 deadlines line up with the
    original plan to the second."""
    drv, task, stages = _run(tmp_path, monkeypatch, "lower-compiler-tilelang-cuda-ptx",
                             total=600.0, extra_rows=["[stage=1-tilelang] v1"],
                             cfg={"budget_total_secs": 900, "round_offset": 4,
                                  "checkpoint_on_advance": True, "checkpoint_drain_secs": 0})
    assert [c["timeout"] for c in drv.calls] == pytest.approx([300.0, 300.0])
    assert "**Current stage: `2-cuda`" in drv.calls[0]["prompt"]
    assert "first round after entering `2-cuda`" in _block(drv.calls[0]["prompt"])
    # previous stage's best = a row from before the resume
    assert "commit `old1`" in _block(drv.calls[0]["prompt"])
    assert "This is round **5**" in drv.calls[0]["prompt"]
    assert "total budget 15m" in drv.calls[0]["prompt"]
    assert "remaining time drops to 67% of the total budget" in drv.calls[0]["prompt"]
    assert [h["reason"] for h in stages["history"]] == [
        "resume (highest stage prefix seen in ledger)", "time gate", "time gate"]
    assert stages["checkpoints"][0] == "01-1-tilelang-to-2-cuda"
    meta = json.loads((task.dir / "logs" / "checkpoints" / "01-1-tilelang-to-2-cuda"
                       / "meta.json").read_text())
    assert meta["remaining_s"] == pytest.approx(600.0) and meta["round_offset"] == 4
    assert meta["budget_total_s"] == pytest.approx(900.0)


def test_idle_advances_instead_of_converging(tmp_path, monkeypatch):
    drv, task, stages = _run(tmp_path, monkeypatch, "lower-rewrite-cute-cuda-ptx", total=900.0,
                             cfg={"max_round_secs": 50, "max_idle": 2, "idle_advances": True},
                             plan=lambda n: {"change": False})
    reasons = [h["reason"] for h in stages["history"]]
    assert reasons == ["start", "2 consecutive rounds with no changes in this stage",
                       "2 consecutive rounds with no changes in this stage"]
    assert len(drv.calls) == 6 and task._exit_reason == "converged"   # converges only in last stage


def test_idle_advances_resets_streak_on_time_gate(tmp_path, monkeypatch):
    """One idle round at a stage's tail + a time-gate switch: the new stage counts from 0, so it
    does not switch early right away because of the old count."""
    def plan(n):
        return {"change": n not in (1, 3)}       # the second round of each stage is idle
    drv, task, stages = _run(tmp_path, monkeypatch, "lower-compiler-tilelang-cuda-ptx",
                             total=900.0, plan=plan,
                             cfg={"max_round_secs": 150, "max_idle": 2, "idle_advances": True})
    assert [h["reason"] for h in stages["history"]] == ["start", "time gate", "time gate"]
    assert task._exit_reason == "budget_exhausted" and len(drv.calls) == 6


def test_idle_advances_never_applies_to_locked_runs(tmp_path, monkeypatch):
    drv, task, stages = _run(tmp_path, monkeypatch, "lower-compiler-tilelang-cuda-ptx",
                             total=900.0, plan=lambda n: {"change": False},
                             cfg={"lock_stage": "1-tilelang", "max_round_secs": 100,
                                  "max_idle": 2, "idle_advances": True})
    assert [h["stage"] for h in stages["history"]] == ["1-tilelang"]
    assert len(drv.calls) == 2 and task._exit_reason == "converged"
