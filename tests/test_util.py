from __future__ import annotations

import pathlib
import re

import pytest

from hiker import util


def test_now_iso_and_ts():
    s = util.now_iso()
    assert s.endswith("Z") and "T" in s
    assert isinstance(util.now_ts(), float)


def test_file_lock_creates_sidecar(tmp_path):
    target = tmp_path / "data.csv"
    with util.file_lock(target):
        target.write_text("x")
    assert (tmp_path / "data.csv.lock").exists()
    assert target.read_text() == "x"


def test_json_roundtrip_and_defaults(tmp_path):
    p = tmp_path / "sub" / "o.json"
    util.write_json(p, {"a": 1, "\u4e2d": "\u6587"})   # non-ASCII round trip (ensure_ascii=False)
    assert util.read_json(p) == {"a": 1, "\u4e2d": "\u6587"}
    assert util.read_json(tmp_path / "missing.json", default={"d": 1}) == {"d": 1}
    bad = tmp_path / "bad.json"
    bad.write_text("{not json")
    assert util.read_json(bad, default=None) is None


def test_write_json_falls_back_in_place_on_ebusy(tmp_path, monkeypatch):
    # on Lustre, renaming over a single-file bind mount source fails with EBUSY: fall back
    # to in-place overwrite, same inode, no tmp left behind
    import errno
    import os

    p = tmp_path / "state.json"
    util.write_json(p, {"old": "x" * 100})
    ino = p.stat().st_ino

    def busy(src, dst):
        raise OSError(errno.EBUSY, "Device or resource busy")

    monkeypatch.setattr(os, "replace", busy)
    util.write_json(p, {"new": 1})
    assert util.read_json(p) == {"new": 1}
    assert p.stat().st_ino == ino
    assert list(tmp_path.glob("*.tmp")) == []


def test_write_json_other_oserror_still_raises(tmp_path, monkeypatch):
    import errno
    import os

    def denied(src, dst):
        raise OSError(errno.EACCES, "Permission denied")

    monkeypatch.setattr(os, "replace", denied)
    with pytest.raises(OSError):
        util.write_json(tmp_path / "o.json", {"a": 1})
    assert list(tmp_path.glob("*.tmp")) == []


def test_csv_append_read_write(tmp_path):
    p = tmp_path / "t.csv"
    assert util.read_csv(p) == []  # missing -> []
    util.append_csv(p, ["a", "b"], {"a": 1, "b": None})
    util.append_csv(p, ["a", "b"], {"a": 2, "b": "y"})
    rows = util.read_csv(p)
    assert [r["a"] for r in rows] == ["1", "2"]
    assert rows[0]["b"] == ""  # None -> ""
    util.write_csv(p, ["a"], [{"a": 9, "extra": "dropped"}])
    assert util.read_csv(p) == [{"a": "9"}]


def test_geomean():
    assert util.geomean([]) is None
    assert util.geomean([0, -1]) is None
    assert util.geomean([2.0, 8.0]) == pytest.approx(4.0)


def test_fmt():
    assert util.fmt(None) == ""
    assert util.fmt(1.23456789, 3) == "1.235"


def test_human_secs():
    assert util.human_secs(45) == "45s"
    assert util.human_secs(120) == "2m"
    assert util.human_secs(3661) == "1h1m"


def test_repo_root_and_bench_repo(monkeypatch, tmp_path):
    monkeypatch.setenv("HIKER_ROOT", str(tmp_path))
    assert util.repo_root() == tmp_path
    monkeypatch.delenv("HIKER_ROOT", raising=False)
    assert util.repo_root() == pathlib.Path(util.__file__).resolve().parents[2]

    monkeypatch.setenv("HIKER_BENCH_REPO", str(tmp_path / "bench"))
    assert util.bench_repo() == tmp_path / "bench"
    monkeypatch.delenv("HIKER_BENCH_REPO", raising=False)
    monkeypatch.setenv("HIKER_ROOT", str(tmp_path))
    assert util.bench_repo() == tmp_path / "bench_repo"


def test_workloads_csv(monkeypatch, tmp_path):
    monkeypatch.setenv("HIKER_WORKLOADS_CSV", str(tmp_path / "w.csv"))
    assert util.workloads_csv() == tmp_path / "w.csv"
    monkeypatch.delenv("HIKER_WORKLOADS_CSV", raising=False)
    monkeypatch.setenv("HIKER_ROOT", str(tmp_path))
    assert util.workloads_csv() == tmp_path / "data" / "sol_execbench_workloads.csv"


def test_make_run_id_without_slug_keeps_old_format():
    rid = util.make_run_id("ralph_loop", "", ts=0)
    assert re.fullmatch(r"\d{6}-\d{6}-ralph_loop", rid)
    assert util.make_run_id("ralph_loop", ts=0) == rid


def test_make_run_id_appends_slug():
    rid = util.make_run_id("ralph_loop", "lower-rewrite-kimi-011-rope", ts=0)
    assert rid == util.make_run_id("ralph_loop", ts=0) + "-lower-rewrite-kimi-011-rope"
    assert util.is_conventional_run_name(rid, "ralph_loop")


@pytest.mark.parametrize("bad", ["-x", "a/b", "a b", "\u4e2d\u6587", "x" * 65, ".hidden"])
def test_bad_slug_rejected(bad):
    with pytest.raises(ValueError):
        util.make_run_id("ralph_loop", bad)


@pytest.mark.parametrize("name,ok", [
    ("261012-120132-ralph_loop", True),
    ("261012-120132-ralph_loop-lower-rewrite-kimi-011-rope", True),
    ("261012-120132-ralph_loop-v1.2_x", True),
    ("261012-120132-flame_chase", False),          # flow does not match
    ("261012-120132-ralph_loop-", False),           # empty slug must not leave a trailing dash
    ("flame-l1x5-20260917", False),
    ("261012-120132-ralph_loopx", False),
])
def test_is_conventional_run_name(name, ok):
    assert util.is_conventional_run_name(name, "ralph_loop") is ok


def test_cmd_new_with_slug(tmp_path, monkeypatch):
    import argparse

    from hiker.cli import main as cli
    (tmp_path / "flows" / "ralph_loop").mkdir(parents=True)
    (tmp_path / "flows" / "ralph_loop" / "flow.py").write_text("")
    monkeypatch.setenv("HIKER_ROOT", str(tmp_path))
    assert cli.cmd_new(argparse.Namespace(flow="ralph_loop", slug="crit-deepseek")) == 0
    (d,) = (tmp_path / "runs").iterdir()
    assert util.is_conventional_run_name(d.name, "ralph_loop") and d.name.endswith("-crit-deepseek")
    assert d.name in (d / "run.yaml").read_text()
    assert cli.cmd_new(argparse.Namespace(flow="ralph_loop", slug="bad/slug")) == 2
    assert len(list((tmp_path / "runs").iterdir())) == 1


def test_new_codex_example_overrides_claude_defaults(tmp_path, monkeypatch):
    import argparse

    import yaml

    from hiker.cli import main as cli
    from hiker.flow import build_agents

    monkeypatch.setenv("HIKER_ROOT", str(tmp_path))
    assert cli.cmd_new(argparse.Namespace(flow="live_weave", slug="")) == 0
    (run,) = (tmp_path / "runs").iterdir()
    template = (run / "run.yaml").read_text()
    example = re.sub(r"^    # (?=- \{name: codex,|   base_url: https://api\.deepseek\.com\})",
                     "    ", template, flags=re.MULTILINE)
    cfg = yaml.safe_load(example)["flow"]
    claude, codex = build_agents(cfg["agents"], defaults=cfg["agent_defaults"])
    assert (run / "secrets.env").read_text() == "DEEPSEEK_API_KEY=\n"
    assert claude.driver.api_key_env == "DEEPSEEK_API_KEY"
    assert claude.driver.model == "deepseek-flash"
    assert claude.driver.base_url == "https://api.deepseek.com/anthropic"
    assert codex.driver.name == "codex"
    assert codex.driver.api_key_env == "DEEPSEEK_API_KEY"
    assert codex.driver.model == "deepseek-v4-pro"
    assert codex.driver.base_url == "https://api.deepseek.com"


def test_nested_flow_name_dashed_in_run_id():
    """A nested flow's / (flows/ralph_loop_variants/cute-only) becomes - in the dir name."""
    flow = "ralph_loop_variants/cute-only"
    rid = util.make_run_id(flow, "deepseek-l1x4", ts=0)
    assert "/" not in rid and rid.endswith("-ralph_loop_variants-cute-only-deepseek-l1x4")
    assert util.is_conventional_run_name(rid, flow)
    assert util.is_conventional_run_name(util.make_run_id(flow, ts=0), flow)
    assert not util.is_conventional_run_name(rid, "ralph_loop")
    assert util.run_id_flow("ralph_loop") == "ralph_loop"     # top-level names unchanged


def test_cmd_new_nested_flow(tmp_path, monkeypatch, capsys):
    """Flow name = relative path of a directory under flows/ containing flow.py; may be nested."""
    import argparse

    import yaml

    from hiker.cli import main as cli
    flow = "ralph_loop_variants/cute-only"
    (tmp_path / "flows" / flow).mkdir(parents=True)
    (tmp_path / "flows" / flow / "flow.py").write_text("")
    (tmp_path / "flows" / "lite_x" / "__pycache__").mkdir(parents=True)  # shell with only a cache
    monkeypatch.setenv("HIKER_ROOT", str(tmp_path))
    assert cli.cmd_new(argparse.Namespace(flow=flow, slug="")) == 0
    (d,) = (tmp_path / "runs").iterdir()              # one directory level; / does not create two
    assert util.is_conventional_run_name(d.name, flow)
    assert yaml.safe_load((d / "run.yaml").read_text())["flow"]["name"] == flow
    # a group directory has no flow.py and is not a flow; neither is an empty shell
    for bad in ("ralph_loop_variants", "lite_x", "cute-only"):
        assert cli.cmd_new(argparse.Namespace(flow=bad, slug="")) == 2
    assert f"choices: {flow}" in capsys.readouterr().err
    assert len(list((tmp_path / "runs").iterdir())) == 1
