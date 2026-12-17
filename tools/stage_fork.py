#!/usr/bin/env python3
"""stage_fork -- fork new runs from the stage-switch checkpoints of the multi-level lowering
`-script` flow (ralph_loop_staged).

Experiment shape ("lowering vs. no lowering"): A runs all three stages as planned (high-level DSL ->
CUDA -> PTX); B forks off at the moment A switches to stage 2 and stays in stage 1, using up A's
remaining budget; C forks off at the moment A switches to stage 3 and stays in stage 2, using up the
remaining budget. Each task ends up with three results: A / B / C.

Checkpoints are written by the flow at the moment of the stage switch (run.yaml sets
`flow.checkpoint_on_advance: true`, see the docstring at the top of flow.py):
    runs/<A>/tasks/<task>/logs/checkpoints/NN-<old stage>-to-<new stage>/{task/, meta.json}
A fork run = A's run.yaml verbatim, with only five changes:
    select.budget          = A's remaining budget at the checkpoint (seconds)
    flow.lock_stage        = the checkpoint's old stage (the fork continues in it, no more switches)
    flow.round_offset      = number of rounds A has run (prompt round numbers continue A's JOURNAL)
    flow.budget_total_secs = the total budget A shows (the prompt's "total budget" is shown as A's)
    flow.fork_of           = provenance (recorded only)
All other configuration (model / effort / GPUs / evaluation / gate / round cap) is unchanged;
A's flow directory copy and secrets.env are copied over verbatim.
Task directory = the checkpoint's task/; in its **text files** every absolute path of A's run
directory is replaced with the fork run's (SPEC / STATE / JOURNAL, the ledger's detail_csv, working
paths the agent hard-coded -- the fork run's container cannot see A's directory); `.git/` internals
and binary files are left alone.

Usage (from the repo root):
    python tools/stage_fork.py fork <A run> <checkpoint dir> [--slug S] [--launch]
    python tools/stage_fork.py watch <A run> ... [--interval 30] [--state F] [--log F] [--no-launch]
watch monitors the checkpoints of these A runs and, for each one that appears, forks and starts
`hiker run` in the background; forks already made are recorded in --state (default
`<A's parent dir>/_stage_fork-state.json`), so a restart never forks twice; it exits once all of A's
launchers have exited and a final pass finds no new checkpoints. Fork run slug: the first `-A-` in
A's slug is replaced with `-B-` / `-C-` (the letter is the old stage's position, counting from B);
if A's slug has no `-A-`, `-forkB` / `-forkC` is appended.
"""
from __future__ import annotations

import argparse
import json
import os
import pathlib
import re
import shutil
import subprocess
import sys
import time
import traceback

import yaml

from hiker import util

BRANCH_LETTERS = "BCD"           # old stage = stage 1 / 2 / 3 -> B / C / D
REWRITE_MAX_BYTES = 16 << 20


def run_slug(run_name: str, flow_name: str) -> str:
    """Extract the slug from a run directory name (`yymmdd-hhmmss-<flow>-<slug>`); "" if none."""
    m = re.fullmatch(rf"\d{{6}}-\d{{6}}-{re.escape(util.run_id_flow(flow_name))}(?:-(.+))?",
                     run_name)
    if not m:
        raise ValueError(f"run directory name {run_name!r} does not match "
                         f"yymmdd-hhmmss-{flow_name}[-slug]")
    return m.group(1) or ""


def fork_slug(a_slug: str, stage_index: int) -> str:
    letter = BRANCH_LETTERS[stage_index]
    slug = (a_slug.replace("-A-", f"-{letter}-", 1) if "-A-" in a_slug
            else f"{a_slug}-fork{letter}" if a_slug else f"fork{letter}")
    return util.check_run_slug(slug)


def _flow_dir(run_dir: pathlib.Path, cfg: dict) -> pathlib.Path:
    fdir = (cfg.get("flow") or {}).get("dir")
    if fdir:
        p = pathlib.Path(fdir)
        return p if p.is_absolute() else run_dir / p
    return util.repo_root() / "flows" / cfg["flow"]["name"]


def find_checkpoints(a_run: pathlib.Path) -> list:
    """All completed checkpoints in an A run: [(task dir, checkpoint dir, meta)], sorted by name.

    Ones ending in `.tmp` are not finished yet and are skipped.
    """
    out = []
    for meta_path in sorted(pathlib.Path(a_run).glob("tasks/*/logs/checkpoints/*/meta.json")):
        ck = meta_path.parent
        if ck.name.endswith(".tmp"):
            continue
        try:
            meta = json.loads(meta_path.read_text())
        except (OSError, ValueError):
            continue                                  # unreadable: retry next pass, keep watching
        out.append((ck.parents[2], ck, meta))
    return out


def rewrite_paths(root: pathlib.Path, old: str, new: str) -> int:
    """Replace old with new in the text files under root; return how many files were changed.

    Skips .git/, symlinks, binaries, and files larger than REWRITE_MAX_BYTES.
    """
    n, ob = 0, old.encode()
    for p in pathlib.Path(root).rglob("*"):
        if ".git" in p.parts or p.is_symlink() or not p.is_file():
            continue
        if p.stat().st_size > REWRITE_MAX_BYTES:
            continue
        data = p.read_bytes()
        if ob not in data:
            continue
        try:
            text = data.decode("utf-8")
        except UnicodeDecodeError:
            continue
        p.write_text(text.replace(old, new), encoding="utf-8")
        n += 1
    return n


def make_fork(a_run, ckpt, *, slug: str = "", runs_root=None, ts=None) -> pathlib.Path:
    """Create a fork run from a checkpoint (without starting it); return the new run directory."""
    a_run, ckpt = pathlib.Path(a_run).resolve(), pathlib.Path(ckpt).resolve()
    cfg = yaml.safe_load((a_run / "run.yaml").read_text()) or {}
    meta = json.loads((ckpt / "meta.json").read_text())
    flow_name = cfg["flow"]["name"]
    labels = json.loads((_flow_dir(a_run, cfg) / "stages.json").read_text())["labels"]
    idx = labels.index(meta["from_stage"])
    slug = slug or fork_slug(run_slug(a_run.name, flow_name), idx)
    runs_root = pathlib.Path(runs_root or a_run.parent)
    ts = time.time() if ts is None else ts
    while (runs_root / util.make_run_id(flow_name, slug, ts=ts)).exists():
        ts += 1                                       # two same-named forks in the same second
    new = runs_root / util.make_run_id(flow_name, slug, ts=ts)
    new.mkdir(parents=True)

    fl = cfg["flow"]
    if fl.get("dir"):
        shutil.copytree(_flow_dir(a_run, cfg), new / "flow",
                        ignore=shutil.ignore_patterns("__pycache__"))
        fl["dir"] = "flow"
    if (a_run / "secrets.env").exists():
        shutil.copy2(a_run / "secrets.env", new / "secrets.env")
        os.chmod(new / "secrets.env", 0o600)
    task_dst = new / "tasks" / pathlib.Path(meta["task_dir"]).name
    shutil.copytree(ckpt / "task", task_dst, symlinks=True)
    n_rewritten = rewrite_paths(task_dst, str(a_run), str(new))

    sel = cfg.setdefault("select", {})
    sel["budget"] = int(meta["remaining_s"])
    for op in sel.get("operators") or []:
        if isinstance(op, dict) and "budget" in op:
            op["budget"] = int(meta["remaining_s"])
    fl["lock_stage"] = meta["from_stage"]
    fl["round_offset"] = int(meta["round_offset"])
    fl["budget_total_secs"] = float(meta["budget_total_s"])
    fl["fork_of"] = {"run": a_run.name, "checkpoint": ckpt.name, "at_utc": meta["at_utc"],
                     "head": meta.get("head")}
    header = (f"# {new.name}\n"
              f"# Forked from checkpoint {ckpt.name} of {a_run.name} ({meta['at_utc']}): "
              f"locked to {meta['from_stage']}, "
              f"budget = A's remaining {util.human_secs(meta['remaining_s'])}, "
              f"round numbers continue after A's round {meta['round_offset']}.\n"
              f"# Generated by tools/stage_fork.py; identical to A's run.yaml except "
              f"select.budget and flow.lock_stage / round_offset / budget_total_secs / fork_of.\n")
    (new / "run.yaml").write_text(header + yaml.safe_dump(cfg, allow_unicode=True,
                                                          sort_keys=False))
    util.write_json(new / "fork.json", {
        "from_run": a_run.name, "checkpoint": ckpt.name, "branch": BRANCH_LETTERS[idx],
        "slug": slug, "lock_stage": meta["from_stage"], "created_utc": util.now_iso(),
        "files_path_rewritten": n_rewritten, "meta": meta})
    return new


def launch_run(run_dir: pathlib.Path) -> subprocess.Popen:
    """Start `hiker run` in the background (new session, detached from this process); output goes
    to <run>/hiker-run.out."""
    out = open(pathlib.Path(run_dir) / "hiker-run.out", "ab")    # noqa: SIM115 -- handed to the child process
    return subprocess.Popen(["hiker", "run", str(run_dir)], stdout=out, stderr=subprocess.STDOUT,
                            stdin=subprocess.DEVNULL, start_new_session=True,
                            cwd=str(util.repo_root()))


def launcher_alive(run_dir: pathlib.Path) -> bool:
    target = str(pathlib.Path(run_dir).resolve()).encode()
    for d in pathlib.Path("/proc").iterdir():
        if not d.name.isdigit():
            continue
        try:
            argv = (d / "cmdline").read_bytes().split(b"\0")
        except OSError:
            continue
        if any(a.endswith(b"hiker") for a in argv[:2]) and b"run" in argv and target in argv:
            return True
    return False


def watch(a_runs, *, state_path, interval: float = 30.0, launch: bool = True,
          once: bool = False, log=print, alive=launcher_alive, max_errors: int = 3) -> dict:
    """Watch for checkpoints and fork automatically. Returns the bookkeeping dict
    (key = `<A run>/<task>/<checkpoint>`)."""
    a_runs = [pathlib.Path(a).resolve() for a in a_runs]
    state = util.read_json(state_path, {}) or {}
    last_pass = False
    while True:
        for a in a_runs:
            for task_dir, ck, meta in find_checkpoints(a):
                key = f"{a.name}/{task_dir.name}/{ck.name}"
                rec = state.get(key) or {}
                if rec.get("fork") or rec.get("errors", 0) >= max_errors:
                    continue
                try:
                    new = make_fork(a, ck)
                except Exception:
                    rec["errors"] = rec.get("errors", 0) + 1
                    state[key] = rec
                    util.write_json(state_path, state)
                    log(f"fork failed {key} (attempt {rec['errors']}):\n{traceback.format_exc()}")
                    continue
                state[key] = {"fork": new.name, "lock_stage": meta["from_stage"],
                              "budget_s": int(meta["remaining_s"]),
                              "created_utc": util.now_iso()}
                util.write_json(state_path, state)
                log(f"forked {key} -> {new.name} (locked to {meta['from_stage']}, "
                    f"budget {util.human_secs(meta['remaining_s'])})")
                if launch:
                    launch_run(new)
                    log(f"started hiker run {new.name}")
        if once or last_pass:
            return state
        if not any(alive(a) for a in a_runs):
            last_pass = True                          # launchers all gone: one last pass, then stop
            continue
        time.sleep(interval)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    f = sub.add_parser("fork", help="create a fork run from one checkpoint")
    f.add_argument("a_run")
    f.add_argument("checkpoint")
    f.add_argument("--slug", default="")
    f.add_argument("--launch", action="store_true")
    w = sub.add_parser("watch",
                       help="watch A runs' checkpoints, fork and start automatically")
    w.add_argument("a_runs", nargs="+")
    w.add_argument("--interval", type=float, default=30.0)
    w.add_argument("--state", default=None)
    w.add_argument("--log", default=None)
    w.add_argument("--no-launch", action="store_true")
    a = ap.parse_args(argv)

    if a.cmd == "fork":
        new = make_fork(a.a_run, a.checkpoint, slug=a.slug)
        print(new)
        if a.launch:
            launch_run(new)
        return 0

    state_path = a.state or pathlib.Path(a.a_runs[0]).resolve().parent / "_stage_fork-state.json"

    def log(msg):
        line = f"[stage_fork {util.now_iso()}] {msg}"
        print(line, flush=True)
        if a.log:
            with open(a.log, "a") as fh:
                fh.write(line + "\n")

    log(f"watching {len(a.a_runs)} A run(s), interval {a.interval}s, state {state_path}")
    watch(a.a_runs, state_path=state_path, interval=a.interval, launch=not a.no_launch, log=log)
    log("all A launchers have exited, done")
    return 0


if __name__ == "__main__":
    sys.exit(main())
