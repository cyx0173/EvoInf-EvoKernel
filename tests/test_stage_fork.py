"""tools/stage_fork.py: fork stage-locked runs from the `-script` flow's stage-switch checkpoints.

Hermetic: only builds a fake A run in tmp (run.yaml / flow copy / secrets / checkpoints);
no processes, no docker.
"""
from __future__ import annotations

import importlib.util
import json
import pathlib
import stat
import sys

import pytest
import yaml

from hiker import util
from hiker.orchestrator import plan

ROOT = pathlib.Path(__file__).resolve().parents[1]
_spec = importlib.util.spec_from_file_location("stage_fork_tool", ROOT / "tools" / "stage_fork.py")
sf = importlib.util.module_from_spec(_spec)
sys.modules["stage_fork_tool"] = sf
_spec.loader.exec_module(sf)

FLOW = "ralph_loop_variants/lower-compiler-tilelang-cuda-ptx-script"
TS = 1_793_000_000.0


def _a_run(tmp_path, slug="stagefork-A-deepseek-L2-068-gelu-ffn-bwd"):
    runs = tmp_path / "runs"
    a = runs / util.make_run_id(FLOW, slug, ts=TS)
    (a / "flow" / "prompts").mkdir(parents=True)
    (a / "flow" / "__pycache__").mkdir()
    (a / "flow" / "__pycache__" / "flow.cpython-312.pyc").write_bytes(b"\0")
    (a / "flow" / "flow.py").write_text("# flow\n")
    (a / "flow" / "prompts" / "round.md").write_text("{{ROUND_HUMAN}}\n")
    (a / "flow" / "stages.json").write_text(json.dumps({"labels": ["1-tilelang", "2-cuda",
                                                                   "3-ptx"]}))
    (a / "secrets.env").write_text("DEEPSEEK_API_KEY=sk-test\n")
    (a / "secrets.env").chmod(0o600)
    cfg = {"select": {"operators": ["L2/068_gelu_approximate_feedforward_backward"],
                      "budget": "12h"},
           "memory_sharing": False,
           "flow": {"name": FLOW, "dir": "flow", "min_round_secs": 120, "max_idle": 5,
                    "max_round_secs": 14400, "checkpoint_on_advance": True,
                    "agent_defaults": {"driver": "claude", "effort": "max"},
                    "agents": [{"name": "deepseek", "model": "deepseek-flash"}]},
           "parallel": {"tasks": 1, "evals": 1},
           "eval": {"abab": True, "per_workload_timeout": 1800}, "eval_timeout": 4000}
    (a / "run.yaml").write_text("# A\n" + yaml.safe_dump(cfg, sort_keys=False))
    task = a / "tasks" / "L2__068_gelu_approximate_feedforward_backward"
    for i, (frm, to, left, off) in enumerate([("1-tilelang", "2-cuda", 28800.4, 2),
                                              ("2-cuda", "3-ptx", 14400.0, 4)], 1):
        ck = task / "logs" / "checkpoints" / f"{i:02d}-{frm}-to-{to}"
        snap = ck / "task"
        (snap / "submit" / ".git").mkdir(parents=True)
        (snap / "submit" / ".git" / "config").write_text(f"# {a}\n")
        (snap / "submit" / "kernel.py").write_text(f'CACHE = "{task}/.cache"\nV = {i}\n')
        (snap / "state").mkdir()
        (snap / "state" / "STATE.md").write_text(f"probe: {task}/work/p.py\n")
        (snap / "ledger").mkdir()
        (snap / "ledger" / "submissions.csv").write_text(
            f"seq,detail_csv\n0,{task}/evals/abc/detail.csv\n")
        (snap / "work").mkdir()
        (snap / "work" / "blob.bin").write_bytes(b"\xff\xfe" + str(a).encode())
        (ck / "meta.json").write_text(json.dumps({
            "from_stage": frm, "to_stage": to, "reason": "time gate",
            "at_utc": "2026-11-08T16:30:00Z", "elapsed_s": 43200 - left, "remaining_s": left,
            "budget_total_s": 43200.0, "round_offset": off, "next_round": off + 1,
            "head": "f" * 40, "task_dir": str(task), "skipped": []}))
    (task / "logs" / "checkpoints" / "03-x-to-y.tmp").mkdir()       # unfinished ones do not count
    return a, task


def test_run_slug_and_fork_slug():
    name = util.make_run_id(FLOW, "stagefork-A-deepseek-L2-068-gelu", ts=TS)
    assert sf.run_slug(name, FLOW) == "stagefork-A-deepseek-L2-068-gelu"
    assert sf.run_slug(util.make_run_id(FLOW, "", ts=TS), FLOW) == ""
    with pytest.raises(ValueError):
        sf.run_slug("not-a-run", FLOW)
    assert sf.fork_slug("stagefork-A-deepseek-L2-068", 0) == "stagefork-B-deepseek-L2-068"
    assert sf.fork_slug("stagefork-A-deepseek-L2-068", 1) == "stagefork-C-deepseek-L2-068"
    assert sf.fork_slug("x-A-y-A-z", 0) == "x-B-y-A-z"                   # only the first one
    assert sf.fork_slug("plain-068", 1) == "plain-068-forkC"
    assert sf.fork_slug("", 0) == "forkB"


def test_find_checkpoints_skips_tmp(tmp_path):
    a, task = _a_run(tmp_path)
    bad = task / "logs" / "checkpoints" / "04-x-to-y"
    bad.mkdir()
    (bad / "meta.json").write_text("{half")                          # unreadable: skipped, no crash
    found = sf.find_checkpoints(a)
    assert [ck.name for _, ck, _ in found] == ["01-1-tilelang-to-2-cuda", "02-2-cuda-to-3-ptx"]
    assert all(t == task for t, _, _ in found)


def test_make_fork_builds_locked_run(tmp_path):
    a, task = _a_run(tmp_path)
    ck = task / "logs" / "checkpoints" / "01-1-tilelang-to-2-cuda"
    new = sf.make_fork(a, ck, ts=TS + 3600)
    assert new.parent == a.parent
    assert util.is_conventional_run_name(new.name, FLOW)
    assert sf.run_slug(new.name, FLOW) == "stagefork-B-deepseek-L2-068-gelu-ffn-bwd"

    text = (new / "run.yaml").read_text()
    assert text.startswith(f"# {new.name}\n") and "Forked from" in text
    cfg = yaml.safe_load(text)
    a_cfg = yaml.safe_load((a / "run.yaml").read_text())
    assert cfg["select"]["budget"] == 28800
    assert plan.parse_duration(cfg["select"]["budget"]) == 28800
    fl, afl = cfg["flow"], a_cfg["flow"]
    assert fl["lock_stage"] == "1-tilelang" and fl["round_offset"] == 2
    assert fl["budget_total_secs"] == 43200.0
    assert fl["fork_of"] == {"run": a.name, "checkpoint": ck.name,
                             "at_utc": "2026-11-08T16:30:00Z", "head": "f" * 40}
    # the rest of the config is identical to A's
    for k in ("lock_stage", "round_offset", "budget_total_secs", "fork_of"):
        fl.pop(k)
    assert fl == afl
    cfg.pop("flow"), a_cfg.pop("flow")
    cfg["select"].pop("budget"), a_cfg["select"].pop("budget")
    assert cfg == a_cfg

    assert (new / "flow" / "flow.py").exists() and not (new / "flow" / "__pycache__").exists()
    assert (new / "secrets.env").read_text() == "DEEPSEEK_API_KEY=sk-test\n"
    assert stat.S_IMODE((new / "secrets.env").stat().st_mode) == 0o600

    nt = new / "tasks" / task.name
    assert (nt / "submit" / "kernel.py").read_text() == f'CACHE = "{nt}/.cache"\nV = 1\n'
    assert str(nt) in (nt / "state" / "STATE.md").read_text()
    assert f"0,{nt}/evals/abc/detail.csv" in (nt / "ledger" / "submissions.csv").read_text()
    assert str(a) in (nt / "submit" / ".git" / "config").read_text()      # .git internals untouched
    assert (nt / "work" / "blob.bin").read_bytes().startswith(b"\xff\xfe")  # binaries untouched
    fork = json.loads((new / "fork.json").read_text())
    assert fork["branch"] == "B" and fork["from_run"] == a.name
    assert fork["files_path_rewritten"] == 3


def test_make_fork_second_checkpoint_is_branch_c_and_avoids_name_clash(tmp_path):
    a, task = _a_run(tmp_path)
    ck = task / "logs" / "checkpoints" / "02-2-cuda-to-3-ptx"
    n1 = sf.make_fork(a, ck, ts=TS + 10)
    n2 = sf.make_fork(a, ck, ts=TS + 10)                 # same second again -> name bumped by 1s
    assert n1 != n2 and n1.exists() and n2.exists()
    cfg = yaml.safe_load((n1 / "run.yaml").read_text())
    assert cfg["flow"]["lock_stage"] == "2-cuda" and cfg["select"]["budget"] == 14400
    assert "stagefork-C-" in n1.name


def test_watch_forks_each_checkpoint_once(tmp_path):
    a, _ = _a_run(tmp_path)
    state_path = tmp_path / "state.json"
    logs = []
    st = sf.watch([a], state_path=state_path, launch=False, once=True, log=logs.append)
    assert sorted(v["lock_stage"] for v in st.values()) == ["1-tilelang", "2-cuda"]
    forks = [a.parent / v["fork"] for v in st.values()]
    assert all(f.is_dir() for f in forks)
    assert len([m for m in logs if m.startswith("forked ")]) == 2
    again = sf.watch([a], state_path=state_path, launch=False, once=True, log=logs.append)
    assert again == st and len(list(a.parent.iterdir())) == 3          # no duplicate forks


def test_watch_exits_after_launchers_stop(tmp_path):
    a, _ = _a_run(tmp_path)
    calls = []

    def alive(_):
        calls.append(1)
        return False

    st = sf.watch([a], state_path=tmp_path / "s.json", launch=False, alive=alive,
                  log=lambda m: None, interval=0)
    assert len(st) == 2 and len(calls) == 1                           # leaves after the last pass


def test_watch_records_errors_and_gives_up(tmp_path, monkeypatch):
    a, _ = _a_run(tmp_path)

    def boom(*_, **__):
        raise RuntimeError("disk full")

    monkeypatch.setattr(sf, "make_fork", boom)
    logs = []
    for _ in range(4):
        st = sf.watch([a], state_path=tmp_path / "s.json", launch=False, once=True,
                      log=logs.append, max_errors=3)
    assert all(v["errors"] == 3 for v in st.values())
    assert sum("fork failed" in m for m in logs) == 6   # 3 tries per checkpoint, then give up


def test_rewrite_paths_skips_large_and_binary(tmp_path, monkeypatch):
    (tmp_path / "a.txt").write_text("/old/x")
    (tmp_path / "b.txt").write_text("/old/y" + "z" * 100)
    (tmp_path / "c.bin").write_bytes(b"\xff/old/")
    monkeypatch.setattr(sf, "REWRITE_MAX_BYTES", 50)
    assert sf.rewrite_paths(tmp_path, "/old", "/new") == 1
    assert (tmp_path / "a.txt").read_text() == "/new/x"
    assert (tmp_path / "b.txt").read_text().startswith("/old")


def test_main_fork_prints_new_run(tmp_path, capsys):
    a, task = _a_run(tmp_path)
    ck = task / "logs" / "checkpoints" / "01-1-tilelang-to-2-cuda"
    assert sf.main(["fork", str(a), str(ck), "--slug", "custom-B-068"]) == 0
    out = pathlib.Path(capsys.readouterr().out.strip())
    assert out.is_dir() and out.name.endswith("-custom-B-068")
