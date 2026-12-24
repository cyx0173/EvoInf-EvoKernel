"""hiker CLI -- both the orchestrator entry point and the entire interface the agent sees.

The --help of `submit` / `status` / `selftest` is the **second track of the submission
protocol** (decision 3): the skill covers workflow and strategy, --help covers the exact
parameters; it shares its source with the implementation, so it never goes stale.
"""

from __future__ import annotations

import argparse
import json
import os
import pathlib
import shutil
import sys
import time
from typing import Optional

from .. import util
from ..bench.adapters.sol_execbench import (
    MODE_FULL,
    MODE_QUICK_HEAD,
    MODE_QUICK_RANDOM,
    SolExecBenchEvaluator,
)
from ..flow import vcs
from ..gpu_runner import client as gpuc, policy as gpolicy, runner as grunner
from ..orchestrator import ledger
from ..submit import outbox, queue as q, quota as squota
from ..submit.broker import checkout_snapshot
from . import op as op_cli


# ---------------------------------------------------------------- locate the task dir
def find_task_dir(explicit: Optional[str] = None) -> pathlib.Path:
    if explicit:
        return pathlib.Path(explicit).resolve()
    env = os.environ.get("HIKER_TASK_DIR")
    if env:
        return pathlib.Path(env).resolve()
    cur = pathlib.Path.cwd().resolve()
    for d in [cur, *cur.parents]:
        if (d / "task" / "manifest.json").exists():
            return d
    sys.exit(
        "Task directory not found: neither the current directory nor any parent has "
        "task/manifest.json.\n"
        "Run inside a task workspace, or set HIKER_TASK_DIR / pass --task-dir."
    )


def _manifest(task_dir: pathlib.Path) -> dict:
    return util.read_json(task_dir / "task" / "manifest.json", {}) or {}


def _agent_name() -> str:
    return os.environ.get("HIKER_AGENT", "")


# ---------------------------------------------------------------- selftest
def _prune_selftest_evals(task_dir: pathlib.Path) -> None:
    """Keep only the latest N selftest eval dirs: selftests are non-authoritative and
    frequent, so evals/ piles up dozens of them, each with detail.csv / traces / stage --
    the main source of bloat in a run dir. The authoritative record is already in
    ledger/selftest.csv (score plus the detail path at the time), so old dirs can go.
    N is overridden by HIKER_SELFTEST_RETAIN (default 8; 0 disables pruning)."""
    try:
        keep = int(os.environ.get("HIKER_SELFTEST_RETAIN", "8"))
    except ValueError:
        keep = 8
    if keep <= 0:
        return
    dirs = sorted((d for d in (task_dir / "evals").glob("selftest-*") if d.is_dir()),
                  key=lambda d: d.name)
    for d in dirs[:-keep]:
        shutil.rmtree(d, ignore_errors=True)


def _run_selftest(task_dir: pathlib.Path, *, mode: str, fraction: float,
                  seed: Optional[int], policy: str, timeout: int,
                  ab: Optional[dict], msg: str,
                  eval_root: Optional[pathlib.Path] = None,
                  commit: Optional[str] = None, tag: str = ""):
    """The selftest itself: evaluate + record in selftest.csv. Shared by `hiker selftest`
    and the submit precheck.

    ``eval_root`` is the tree being evaluated (defaults to task_dir = the current
    workspace); the submit precheck passes a commit snapshot and records it with an
    explicit ``commit`` -- the snapshot is clean and must not be logged as a "dirty
    workspace". Evaluation always uses the eval image (CuTe DSL 4.4.2), the same stack
    as the official evaluation.
    """
    m = _manifest(task_dir)
    stamp = time.strftime("%Y%m%d-%H%M%S", time.gmtime())
    out = task_dir / "evals" / f"selftest-{stamp}{tag}"
    res = SolExecBenchEvaluator().evaluate(
        eval_root or task_dir, mode=mode, out_dir=out, fraction=fraction, seed=seed,
        policy=policy, timeout=timeout, ab=ab)
    _prune_selftest_evals(task_dir)

    if commit is None:
        head = vcs.head(task_dir / "submit") or ""
        commit = "" if vcs.is_dirty(task_dir / "submit") else head
    else:
        head = commit
    _record_selftest(task_dir, {
        "ts_utc": util.now_iso(), "task_id": m.get("task_id", ""), "agent": _agent_name(),
        "commit": commit, "commit_ts": vcs.commit_time(task_dir / "submit", head),
        "msg": msg, "mode": res.mode, "n_workloads": res.n_total,
        "n_passed": res.n_passed, "n_total": res.n_total,
        "score_mean": f"{res.score_mean:.4f}",
        "latency_geomean_ms": util.fmt(res.latency_geomean_ms),
        "speedup_vs_sol_geomean": util.fmt(res.speedup_vs_sol_geomean, 4),
        "metric": res.metric,
        "speedup_vs_baseline_geomean": util.fmt(res.speedup_vs_baseline_geomean, 4),
        "gpu": res.eval_meta.get("gpu", ""), "duration_s": res.eval_meta.get("duration_s", ""),
        "status": res.status, "seed": seed if seed is not None else "",
        "detail_csv": res.detail_csv,
    })
    return res


def _record_selftest(task_dir: pathlib.Path, row: dict) -> None:
    """Append one selftest.csv row. In the agent container ledger/ is read-only, so the
    host records it on our behalf (`submit/outbox.py`)."""
    if outbox.is_direct(task_dir):
        ledger.append_selftest(task_dir, row)
    else:
        outbox.post_selftest(task_dir, row)


def _metric_hint(metric: str) -> str:
    if metric == "speedup":
        return "metric=speedup: mean speedup over baseline, 1.0=on par, failures=0"
    return "metric=sol_score: 0.5=on par with baseline, 1.0=SOL"


def _print_selftest(res, title: str = "selftest") -> None:
    print(f"\n{title} [{res.mode}] {res.n_passed}/{res.n_total} passed")
    print(f"  score_mean            = {res.score_mean:.4f}   ({_metric_hint(res.metric)})")
    print(f"  latency_geomean_ms    = {util.fmt(res.latency_geomean_ms)}")
    print(f"  speedup_vs_baseline   = {util.fmt(res.speedup_vs_baseline_geomean, 4)}   "
          "(geomean over passing workloads)")
    if res.speedup_vs_sol_geomean is not None:
        print(f"  speedup_vs_sol_geomean= {util.fmt(res.speedup_vs_sol_geomean, 4)}   "
              "(<=1.0, 1.0=SOL)")
    print(f"  gpu={res.eval_meta.get('gpu')} duration={res.eval_meta.get('duration_s')}s "
          f"waited={res.eval_meta.get('waited_s')}s image={res.eval_meta.get('image') or '-'}")
    print(f"  details: {res.detail_csv}")
    if res.error:
        print(f"  ⚠️  {res.error}")
    if res.mode != MODE_FULL:
        print("  ⚠️  Quick-test scores are **not comparable** to official full-eval scores; "
              "use them only as a hill-climbing signal.")
    sys.stdout.flush()  # stderr rejection text follows; without a flush the order flips when piped


def cmd_selftest(a) -> int:
    task_dir = find_task_dir(a.task_dir)
    if a.full:
        mode, seed, frac = MODE_FULL, None, 1.0
    elif a.random is not None:
        seed = a.seed if a.seed is not None else int(time.time())
        mode, frac = MODE_QUICK_RANDOM, a.random
    else:
        mode, seed, frac = MODE_QUICK_HEAD, None, a.fraction
    ab = {"enabled": True, "jitter_tol": a.jitter_tol, "max_retest": a.max_retest} \
        if a.abab else None
    res = _run_selftest(task_dir, mode=mode, fraction=frac, seed=seed, policy=a.policy,
                        timeout=a.timeout, ab=ab, msg=a.msg or "")
    _print_selftest(res)
    if a.json:
        print(json.dumps(res.to_json(), ensure_ascii=False))
    return 0 if res.status == "ok" else 3


# ---------------------------------------------------------------- submit
#: How long the agent container waits for the host to handle an outbox request. The
#: broker picks up mail once per poll cycle (default 3s), so a reply normally arrives
#: within seconds; if it times out, the launcher is most likely not running (a manually
#: started debug container).
OUTBOX_REPLY_TIMEOUT = 120

#: The quota/interval rules live in `submit/quota.py` (the host uses the same code when
#: ingesting); this is only the agent-side "early reject".
_quota_check = squota.check


def _submit_lock(task_dir: pathlib.Path):
    """Lock for the short critical section. On the host it sits on queue/ (the same lock
    the outbox ingest uses); in the agent container queue/ is read-only, so fall back to
    the outbox -- there it only has to stop two agents in the same container from
    committing concurrently; the host re-checks the authoritative quota."""
    if outbox.is_direct(task_dir):
        return util.file_lock(task_dir / "queue" / ".quota")
    return util.file_lock(outbox.box(task_dir, outbox.SUBMIT) / ".quota")


def _precheck_passed(res) -> bool:
    """Pass condition for the pre-submit selftest: the eval succeeded and **every**
    sampled workload passed."""
    return res.status == "ok" and res.n_total > 0 and res.n_passed == res.n_total


def _reject_quota(err: str) -> int:
    print(f"Submission rejected: {err}", file=sys.stderr)
    print("Use `hiker status` to see quota and history; `hiker selftest` tests for free.",
          file=sys.stderr)
    return 4


def _precheck(task_dir: pathlib.Path, commit: str, a):
    """Run one selftest (eval image) on **this commit's snapshot** and return the EvalResult.

    Evaluate the snapshot, not the workspace: during the precheck the agent (or the other
    agent in live_weave) may still be editing the workspace, and "what was tested" must be
    the same code as "what gets submitted". The snapshot dir name includes the pid so it
    cannot collide with the broker's snapshot of the same commit (`.snap-<commit12>`).
    """
    snap = checkout_snapshot(task_dir, commit, name=f".presnap-{commit[:12]}-{os.getpid()}")
    if snap == task_dir:  # git archive failed: reject rather than pass off the workspace as it
        return None
    full = a.precheck == "full"
    try:
        return _run_selftest(
            task_dir, mode=MODE_FULL if full else MODE_QUICK_HEAD,
            fraction=1.0 if full else 0.25, seed=None, policy=a.policy,
            timeout=a.precheck_timeout, ab=None, eval_root=snap, commit=commit,
            msg=f"submit precheck: {a.message}", tag="-precheck")
    finally:
        shutil.rmtree(snap, ignore_errors=True)


def cmd_submit(a) -> int:
    task_dir = find_task_dir(a.task_dir)
    m = _manifest(task_dir)
    repo = task_dir / "submit"

    # 0) Check quota/interval once without the lock: if over quota, don't waste a GPU
    #    on the pre-submit selftest
    _, err = _quota_check(task_dir, m)
    if err:
        return _reject_quota(err)

    # 1) commit. Quota increment and ledger append go through a short critical section
    #    (the lock is on the ledger, not the workspace, so it does not affect live_weave's
    #    semantics of two uncoordinated agents)
    with _submit_lock(task_dir):
        _, err = _quota_check(task_dir, m)
        if err:
            return _reject_quota(err)
        commit = vcs.commit_all(repo, a.message, author=_agent_name() or None)
    if not commit:
        print("git commit failed (still failing after retries); check `git status`.",
              file=sys.stderr)
        return 5

    # 2) Mandatory pre-submit selftest (**outside the lock**: it takes minutes, and holding
    #    the lock would block the other agent's submit on the same task). On failure:
    #    not enqueued, quota not charged -- this stops submissions that just burn quota,
    #    such as "CuTe DSL written on 4.6.3 doesn't even run on the official 4.4.2 stack"
    #    or "submitted before passing correctness".
    print(f"submit precheck: running selftest on commit {commit[:8]} "
          f"({a.precheck}, eval image)...", flush=True)
    res = _precheck(task_dir, commit, a)
    if res is None:
        print(f"Pre-submit selftest could not run: exporting the snapshot of commit "
              f"{commit[:8]} failed. Not enqueued, quota not charged.",
              file=sys.stderr)
        return 6
    _print_selftest(res, title="submit pre-submit selftest")
    if not _precheck_passed(res):
        print(f"\nSubmission rejected: pre-submit selftest did not pass (status={res.status}, "
              f"{res.n_passed}/{res.n_total} passed). Not enqueued, quota not charged.\n"
              f"commit {commit[:8]} stays in git history; fix it using the details above, "
              f"then `hiker submit` again.",
              file=sys.stderr)
        return 6

    # 3) Check once more before enqueueing: another agent on the same task may have
    #    submitted during the precheck
    pre = {"mode": res.mode, "n_passed": res.n_passed, "n_total": res.n_total,
           "score_mean": round(res.score_mean, 4)}
    if outbox.is_direct(task_dir):
        with _submit_lock(task_dir):
            quota, err = _quota_check(task_dir, m)
            if err:
                print(f"(pre-submit selftest passed, commit {commit[:8]} not enqueued)",
                      file=sys.stderr)
                return _reject_quota(err)
            ticket = q.enqueue(task_dir, {
                "task_id": m.get("task_id", ""), "commit": commit,
                "commit_ts": vcs.commit_time(repo, commit),
                "msg": a.message, "agent": _agent_name(), "precheck": pre,
            })
    else:
        # queue/ is read-only in the agent container: ask the host to enqueue for us; the
        # host re-checks quota/interval under its lock (authoritative)
        rid = outbox.post_submit(task_dir, {"commit": commit, "msg": a.message,
                                            "agent": _agent_name(), "precheck": pre})
        reply = outbox.await_reply(task_dir, rid, timeout=OUTBOX_REPLY_TIMEOUT)
        if reply is None or reply.get("ok") is None:
            state = ("request withdrawn: definitely **not enqueued, quota not charged**"
                     if reply is None else
                     "host picked up the request but sent no reply: **unknown whether it was "
                     "enqueued**; check with `hiker status`")
            print(f"Submission incomplete: the host did not handle the outbox request within "
                  f"{OUTBOX_REPLY_TIMEOUT}s (is the launcher's broker running?). {state}. "
                  f"commit {commit[:8]} is in git history.",
                  file=sys.stderr)
            return 7
        if not reply.get("ok"):
            print(f"(pre-submit selftest passed, commit {commit[:8]} not enqueued)",
                  file=sys.stderr)
            return _reject_quota(str(reply.get("error", "rejected by host")))
        ticket, quota = reply["ticket"], reply.get("quota") or ("?", "?")

    pos = q.position(task_dir, ticket)
    print(f"submitted: ticket={ticket}  commit={commit[:8]}  queue_position={pos}")
    print(f"quota: {quota[0]}/{quota[1]} used")
    print(f"hint: `hiker status {ticket}` to query; `hiker status {ticket} --wait` to block.")
    print("      Keep working while it is queued (read KernelWiki / draft the next version / "
          "selftest other ideas).")
    if a.wait:
        return _wait(task_dir, ticket, a.timeout)
    return 0


# ---------------------------------------------------------------- status
def _print_ticket(task_dir: pathlib.Path, ticket: str) -> int:
    job = q.find(task_dir, ticket)
    if not job:
        print(f"no such ticket: {ticket}", file=sys.stderr)
        return 1
    state = job.get("_state")
    if state != q.DONE:
        pos = q.position(task_dir, ticket) if state == q.PENDING else 0
        print(f"state={state.upper()}  commit={job.get('commit','')[:8]}"
              + (f"  queue_position={pos}" if pos else ""))
        return 2
    r = job.get("result") or {}
    row = next((x for x in ledger.submissions(task_dir) if x.get("ticket") == ticket), {})
    verdict = "ACCEPTED (new best)" if r.get("is_best") else "KEPT (did not beat the best so far)"
    score = r.get("score_mean")
    print(f"state=DONE  {verdict}  eval_status={r.get('eval_status')}  "
          f"score_mean={util.fmt(score, 4)}")
    print(f"  passed={r.get('n_passed')}/{r.get('n_total')}  "
          f"speedup_vs_baseline={util.fmt(r.get('speedup_vs_baseline_geomean'), 4)}  "
          f"speedup_vs_sol_geomean={util.fmt(r.get('speedup_vs_sol_geomean'), 4)}  "
          f"({_metric_hint(r.get('metric') or 'sol_score')})")
    print(f"  detail={r.get('detail_csv')}")
    best = ledger.best_row(task_dir)
    if best:
        print(f"  current best: commit={best.get('commit','')[:8]} "
              f"score_mean={best.get('score_mean')} "
              f"is_this_best={str(r.get('is_best')).lower()}")
    if r.get("error"):
        print(f"  ⚠️  {r['error']}")
    if row.get("verdict"):
        print(f"  gate verdict={row['verdict']}")
    return 0


def _wait(task_dir: pathlib.Path, ticket: str, timeout: int) -> int:
    t0 = time.time()
    while time.time() - t0 < timeout:
        job = q.find(task_dir, ticket)
        if job and job.get("_state") == q.DONE:
            return _print_ticket(task_dir, ticket)
        time.sleep(5)
    print(f"Wait timed out ({timeout}s); the ticket is still queued. "
          f"Check again later with `hiker status {ticket}`.",
          file=sys.stderr)
    return 2


def cmd_status(a) -> int:
    task_dir = find_task_dir(a.task_dir)
    if a.ticket:
        return _wait(task_dir, a.ticket, a.timeout) if a.wait else _print_ticket(task_dir, a.ticket)

    m = _manifest(task_dir)
    pol = m.get("submit_policy", {})
    rows = list(ledger.submissions(task_dir))
    used = len([r for r in rows if r.get("ticket") != "seed"])
    pending = q.list_pending(task_dir)
    print(f"task: {m.get('task_id')}")
    print(f"quota: {used}/{pol.get('max_submissions')} submitted, {len(pending)} queued, "
          f"min interval {pol.get('min_interval_seconds')}s")
    best = ledger.best_row(task_dir)
    if best:
        print(f"best: seq={best.get('seq')} commit={best.get('commit','')[:8]} "
              f"score_mean={best.get('score_mean')} ({best.get('n_passed')}/{best.get('n_total')}) "
              f"speedup_vs_sol={best.get('speedup_vs_sol_geomean')} "
              f"metric={best.get('metric') or 'sol_score'}")
    else:
        print("best: no successful official evaluation yet")
    print("\nsubmission history:")
    print(f"  {'seq':>3} {'ticket':<14} {'commit':<9} {'score':>7} "
          f"{'passed':>8} {'status':<13} msg")
    for r in rows[-15:]:
        print(f"  {r.get('seq',''):>3} {r.get('ticket',''):<14} {r.get('commit','')[:8]:<9} "
              f"{r.get('score_mean',''):>7} "
              f"{str(r.get('n_passed',''))+'/'+str(r.get('n_total','')):>8} "
              f"{r.get('eval_status',''):<13} {r.get('msg','')[:40]}")
    for p in pending:
        print(f"  {'-':>3} {p.get('ticket',''):<14} {p.get('commit','')[:8]:<9} "
              f"{'-':>7} {'-':>8} {'PENDING':<13} {p.get('msg','')[:40]}")
    return 0


# ---------------------------------------------------------------- misc
def cmd_eval(a) -> int:
    task_dir = find_task_dir(a.task_dir)
    out = pathlib.Path(a.out) if a.out else task_dir / "evals" / "manual"
    ab = {"enabled": True} if a.abab else None
    res = SolExecBenchEvaluator().evaluate(task_dir, mode=MODE_FULL, out_dir=out,
                                           policy=a.policy, timeout=a.timeout, ab=ab)
    print(json.dumps(res.to_json(), indent=2, ensure_ascii=False))
    return 0 if res.status == "ok" else 3


def _gpu_run_eval_warning(cmd) -> Optional[str]:
    """Soft hint to the agent when gpu-run hits an eval command; None for non-eval commands."""
    if not grunner.looks_like_eval(cmd):
        return None
    if grunner.is_profiler(cmd):
        return ("[gpu-run] Note: this is an eval command wrapped by a profiler, so it still runs "
                "in the agent image (CuTe DSL 4.6.3 + IKET) -- the profile reflects code compiled "
                "by 4.6.3; correctness and scores are decided by `hiker selftest`.")
    return ("[gpu-run] ⚠️  Eval command detected (sol-execbench). Hand-rolling evals with gpu-run "
            "is **not recommended**:\n"
            "           results don't go into selftest.csv, there is no snapshot and no abab,\n"
            "           so the numbers don't match the official evaluation.\n"
            "           Use `hiker selftest` (quick) / `hiker selftest --full` (full) instead.\n"
            f"           Switched to the eval image {grunner.eval_image()} automatically.")


def cmd_gpu_run(a) -> int:
    if not a.cmd:
        print("usage: hiker gpu-run [-o ABSOLUTE_PATH] <command...> "
              "(do not put `--` before the command)", file=sys.stderr)
        return 2
    warn = _gpu_run_eval_warning(a.cmd)
    if warn:
        print(warn, file=sys.stderr, flush=True)
    res = gpuc.gpu_run(a.cmd, cwd=pathlib.Path.cwd(), timeout=a.timeout, policy=a.policy,
                       stdout_path=a.output, purpose=grunner.PURPOSE_DEV)
    if a.output:
        print(f"[gpu-run] gpu={res.gpu} rc={res.rc} {res.duration_s:.0f}s "
              f"purpose={res.purpose} image={res.image or '-'} → {a.output}")
    else:
        sys.stdout.write(pathlib.Path(res.stdout_path).read_text() if res.stdout_path else "")
    if res.error:
        print(f"[gpu-run] ⚠️  {res.error}", file=sys.stderr)
    return res.rc


def cmd_gpus(a) -> int:
    for g in gpolicy.query():
        print(f"gpu{g.index}  free={g.mem_free_mb:>6}MiB used={g.mem_used_mb:>6}MiB "
              f"util={g.util_pct:>3}%  procs={g.n_procs}  occupied={g.occupied}")
    return 0


def cmd_accel_gen(a) -> int:
    from ..gpu_runner.accel import plugin_gen
    try:
        out = plugin_gen.generate_file(a.spec, a.output)
    except Exception as e:
        print(str(e), file=sys.stderr)
        return 2
    print(f"wrote {out}")
    return 0


def cmd_accel_check(a) -> int:
    from ..gpu_runner.accel import plugin_gen
    try:
        errors, warnings = plugin_gen.check_spec_file(a.spec)
    except Exception as e:
        print(str(e), file=sys.stderr)
        return 2
    for w in warnings:
        print(f"warning: {w}", file=sys.stderr)
    for e in errors:
        print(f"error: {e}", file=sys.stderr)
    if not errors:
        print("ok")
    return 1 if errors else 0


def cmd_new(a) -> int:
    """Create a run-dir skeleton following the naming convention yymmdd-hhmmss-{flow}[-{slug}]."""
    flows_dir = util.repo_root() / "flows"
    # flow name = path, relative to flows/, of a dir containing flow.py; may be nested
    # (ralph_loop_variants/cute-only)
    known = sorted(p.parent.relative_to(flows_dir).as_posix()
                   for p in flows_dir.rglob("flow.py")) if flows_dir.is_dir() else []
    if known and a.flow not in known:
        print(f"unknown flow {a.flow!r}, choices: {', '.join(known)}", file=sys.stderr)
        return 2
    try:
        run_id = util.make_run_id(a.flow, a.slug)
    except ValueError as e:
        print(str(e), file=sys.stderr)
        return 2
    run_dir = util.repo_root() / "runs" / run_id
    run_dir.mkdir(parents=True)
    (run_dir / "run.yaml").write_text(f"""\
# {run_id}
# To start: keep hiker-gpud running, then: hiker run runs/{run_id}
# (The launcher creates the agent container when the run starts and destroys it when it
#  ends -- one container per run, nothing to start by hand.)

select:
  categories:
    L1: {{limit: 5}}
  budget: 2h                   # budget per task

flow:
  name: {a.flow}
  # max_round_secs: 1800       # default cap per round = half the task budget
  # Early exits leave room for more rounds. A timeout ends the current session.
  min_round_secs: 120
  max_idle: 3
  agent_defaults:
    driver: claude
    # No need to set `container`: the launcher injects this run's per-run container name
    # (hiker-run-<first 12 hex of the run dir's sha1>). To reuse an existing container
    # while debugging, set the env var HIKER_REUSE_CONTAINER=<container name>.
    base_url: https://api.deepseek.com/anthropic
    api_key_env: DEEPSEEK_API_KEY   # real value goes in secrets.env next to this file (gitignored)
  agents:
    - {{name: deepseek, model: deepseek-flash}}
    # For a single-agent flow, replace the line above with one of these examples.
    # - {{name: codex, model: deepseek-v4-pro, driver: codex, api_key_env: DEEPSEEK_API_KEY,
    #    base_url: https://api.deepseek.com}}
    # agy (Antigravity CLI) speaks the Gemini protocol; base_url has no /v1beta suffix:
    # - {{name: agy, model: gemini-4-neon, driver: agy, api_key_env: GEMINI_API_KEY,
    #    base_url: https://generativelanguage.googleapis.com}}

parallel: {{tasks: 5, evals: 2}}
gate:     {{eps: 0.005, max_dead_ops: 3}}
gpu:      {{policy: LEAST_OCCUPIED}}   # limit GPUs: gpus: [2,3,4,5] (seed/official eval; unset=all)
submit:   {{max_submissions: 12, min_interval_seconds: 180}}
eval:     {{abab: true, jitter_tol: 0.15, max_retest: 2}}
seed_eval: true
eval_timeout: 2400
drain_timeout: 1800
""")
    sec = run_dir / "secrets.env"
    sec.write_text("DEEPSEEK_API_KEY=\n")
    sec.chmod(0o600)
    print(f"created runs/{run_id}/")
    print(f"  1. fill in the key:  {sec}")
    print(f"  2. edit the config:  {run_dir / 'run.yaml'} (task selection / models / budget)")
    print(f"  3. start:            hiker run runs/{run_id}")
    return 0


def cmd_run(a) -> int:
    from ..orchestrator.launcher import Launcher

    Launcher(pathlib.Path(a.run_dir)).run()
    return 0


def cmd_init(a) -> int:
    from ..orchestrator.launcher import Launcher

    lz = Launcher(pathlib.Path(a.run_dir))
    for tp in lz.plan.tasks:
        d = lz.prepare_task(tp)
        print(f"materialized {tp.task_id} → {d}")
    return 0


def cmd_report(a) -> int:
    rows = ledger.merge_run_ledger(pathlib.Path(a.run_dir))
    if not rows:
        print("(empty)")
        return 0
    cols = list(rows[0].keys())
    print("\t".join(cols))
    for r in rows:
        print("\t".join(str(r.get(c, "")) for c in cols))
    return 0


# ---------------------------------------------------------------- parser
def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="hiker",
        description="hiker: a testbed for kernel-optimization agents. "
                    "Agents mostly use selftest / submit / status.",
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    sub = p.add_subparsers(dest="cmd", required=True)

    def add_task_dir(sp):
        sp.add_argument("--task-dir", default=None,
                        help="task directory (default: search upward from the current "
                             "directory for task/manifest.json, or read HIKER_TASK_DIR)")

    # selftest
    s = sub.add_parser(
        "selftest", help="self-test (non-authoritative, can be run often)",
        description=(
            "Run one evaluation on a borrowed GPU. **Non-authoritative**: only `hiker submit` "
            "scores count.\n\n"
            "Three granularities:\n"
            "  default / --quick   fixed first 25% of workloads -- reproducible and comparable\n"
            "                      across rounds; use it to watch the trend\n"
            "  --random P          random fraction P of workloads -- use it to check you are\n"
            "                      not overfitting to the first 25%\n"
            "  --full              all workloads, but still not gated\n\n"
            "⚠️ Quick tests skip reference timing and use fewer warmup/iterations; their scores "
            "are **not comparable** to the official full evaluation."
        ),
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    add_task_dir(s)
    s.add_argument("--quick", action="store_true",
                   help="(default behavior) fixed first 25%% of workloads")
    s.add_argument("--full", action="store_true", help="all workloads")
    s.add_argument("--random", type=float, metavar="P", default=None,
                   help="random sampling fraction, e.g. --random 0.25")
    s.add_argument("--fraction", type=float, default=0.25,
                   help="fraction for --quick (default 0.25)")
    s.add_argument("--seed", type=int, default=None,
                   help="random seed for --random (default: current time; recorded in the ledger)")
    s.add_argument("--policy", default=gpolicy.LEAST_OCCUPIED, choices=list(gpolicy.POLICIES))
    s.add_argument("--timeout", type=int, default=1800,
                   help="timeout in seconds for the whole evaluation")
    s.add_argument("--abab", action="store_true",
                   help="A/B/A/B live pairing: two back-to-back passes on the same GPU; the live "
                        "A (reference) is only for jitter detection and diagnostics, the scoring "
                        "baseline is still the benchmark's pre-recorded value; jitter triggers an "
                        "automatic retest. Takes about 2x as long; scores resist GPU contention")
    s.add_argument("--jitter-tol", type=float, default=0.15,
                   help="jitter threshold for --abab (relative difference between the two As "
                        "or the two Bs, default 0.15)")
    s.add_argument("--max-retest", type=int, default=2, help="maximum retest rounds for --abab")
    s.add_argument("--msg", default="", help="note recorded in selftest.csv")
    s.add_argument("--json", action="store_true", help="also print JSON")
    s.set_defaults(func=cmd_selftest)

    # submit
    s = sub.add_parser(
        "submit", help="submit to the host for official evaluation (authoritative, quota-limited)",
        description=(
            "`git commit` the current workspace, **force one selftest on that commit first**,\n"
            "and only if it passes put it into the host's evaluation queue.\n\n"
            "Pre-submit selftest (cannot be skipped): it evaluates the commit snapshot using the\n"
            "official evaluation stack's image (CuTe DSL 4.4.2, which differs from the 4.6.3 in\n"
            "your workspace!), by default on the fixed first 25% of workloads; it is enqueued\n"
            "only if **all** sampled workloads pass. Failure -> rc=6, not enqueued, **quota not\n"
            "charged**; the result is still recorded in selftest.csv (msg starts with\n"
            "`submit precheck:`). The precheck borrows a GPU and queues for it; usually a few\n"
            "minutes.\n\n"
            "The ledger and queue (ledger/ queue/) are **read-only** in your container: the host\n"
            "enqueues on your behalf and its quota check is the one that counts; if the host does\n"
            "not handle the request within 2 minutes -> rc=7 (\"withdrawn\" = not enqueued, quota\n"
            "not charged).\n\n"
            "**Asynchronous**: returns a ticket immediately without blocking. Keep working while\n"
            "it is queued and fetch the result with `hiker status <ticket>` (or `--wait` to\n"
            "block).\n\n"
            "Unit of submission = one git commit. Quota is limited and there is a minimum\n"
            "interval; check what is left with `hiker status`.\n"
            "The outer loop may move the workspace back to the best commit so far: start each\n"
            "round with `git log --oneline`."
        ),
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    add_task_dir(s)
    s.add_argument("-m", "--message", required=True,
                   help="submission note (recorded in the ledger; say clearly what changed)")
    s.add_argument("--wait", action="store_true", help="block until the evaluation result is in")
    s.add_argument("--timeout", type=int, default=1800, help="maximum wait in seconds for --wait")
    s.add_argument("--precheck", choices=["quick", "full"], default="quick",
                   help="pre-submit selftest granularity: quick=fixed first 25%% of workloads "
                        "(default), full=all workloads. Cannot be disabled")
    s.add_argument("--precheck-timeout", type=int, default=1800,
                   help="timeout in seconds for the pre-submit selftest (default 1800)")
    s.add_argument("--policy", default=gpolicy.LEAST_OCCUPIED, choices=list(gpolicy.POLICIES),
                   help="GPU selection policy for the pre-submit selftest")
    s.set_defaults(func=cmd_submit)

    # status
    s = sub.add_parser(
        "status", help="query submission results / view quota and history",
        description="Without a ticket: show quota, current best and submission history. "
                    "With a ticket: show the result of that submission.",
    )
    add_task_dir(s)
    s.add_argument("ticket", nargs="?", help="ticket returned by submit")
    s.add_argument("--wait", action="store_true", help="block until the ticket is done")
    s.add_argument("--timeout", type=int, default=1800)
    s.set_defaults(func=cmd_status)

    # gpu-run
    s = sub.add_parser(
        "gpu-run",
        help="borrow a GPU to run one command (script-submission style, queued automatically)",
        description=(
            "Borrow a GPU to run one **development / profiling** command: your own test\n"
            "script, `run-iket ... -- python k.py`, `ncu` (runs as root with SYS_ADMIN, so\n"
            "hardware counters work),\n"
            "etc. It runs in the agent image (CuTe DSL 4.6.3 + IKET, the same image as your\n"
            "workspace).\n\n"
            "⚠️ Using it for evaluation (hand-rolled `sol-execbench ...`) is **not recommended**:\n"
            "results don't go into the ledger, there is no snapshot and no abab, so the numbers\n"
            "don't match the official evaluation. To evaluate use `hiker selftest` /\n"
            "`selftest --full`. When an eval command is detected it prints a warning and\n"
            "**automatically switches to the eval image** (CuTe DSL 4.4.2 = the official stack);\n"
            "eval commands wrapped by run-iket / ncu / nsys count as profiling and stay in the\n"
            "agent image.\n\n"
            "Usage: `hiker gpu-run -o $PWD/out.txt python3 x.py` -- do **not** put `--` before\n"
            "the command (it would be taken as the command itself, rc=127); give `-o` an\n"
            "absolute path."
        ),
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    s.add_argument("--policy", default=gpolicy.LEAST_OCCUPIED, choices=list(gpolicy.POLICIES))
    s.add_argument("--timeout", type=int, default=1800)
    s.add_argument("-o", "--output", default=None,
                   help="write output to a file instead of stdout "
                        "(absolute path, e.g. $PWD/out.txt)")
    s.add_argument("cmd", nargs=argparse.REMAINDER)
    s.set_defaults(func=cmd_gpu_run)

    s = sub.add_parser("gpus", help="show per-GPU usage")
    s.set_defaults(func=cmd_gpus)

    # accelerator plugin generator/checker
    s = sub.add_parser("accel", help="[accelerator] generate/check a vendor plugin from JSON")
    asub = s.add_subparsers(dest="accel_cmd", required=True)
    g = asub.add_parser("gen", help="generate a plugin .py from a filled JSON spec")
    g.add_argument("spec")
    g.add_argument("-o", "--output", default=None)
    g.set_defaults(func=cmd_accel_gen)
    c = asub.add_parser("check", help="check a plugin JSON spec for missing/invalid fields")
    c.add_argument("spec")
    c.set_defaults(func=cmd_accel_check)

    # orchestrator side
    s = sub.add_parser("new",
                       help="[orchestrator] create a run dir following the "
                            "yymmdd-hhmmss-{flow}[-{slug}] convention")
    s.add_argument("flow", help="flow name = path, relative to flows/, of a dir containing "
                                "flow.py; may be nested (e.g. ralph_loop, "
                                "ralph_loop_variants/cute-only); a wrong name lists all choices")
    s.add_argument("--slug", default="",
                   help="dir-name suffix (a human-readable summary, e.g. "
                        "lower-rewrite-deepseek-011-rope); default empty = no suffix. "
                        "Only letters / digits / . _ - allowed")
    s.set_defaults(func=cmd_new)

    s = sub.add_parser("run", help="[orchestrator] run a run")
    s.add_argument("run_dir", help="runs/<run-id> (containing run.yaml)")
    s.set_defaults(func=cmd_run)

    s = sub.add_parser("init", help="[orchestrator] only materialize task dirs, don't run the flow")
    s.add_argument("run_dir")
    s.set_defaults(func=cmd_init)

    s = sub.add_parser("eval", help="[orchestrator] run one official full evaluation directly "
                                    "on a task dir")
    add_task_dir(s)
    s.add_argument("--out", default=None)
    s.add_argument("--abab", action="store_true",
                   help="A/B/A/B live pairing (see selftest --help)")
    s.add_argument("--policy", default=gpolicy.LEAST_OCCUPIED, choices=list(gpolicy.POLICIES))
    s.add_argument("--timeout", type=int, default=2400)
    s.set_defaults(func=cmd_eval)

    s = sub.add_parser("report", help="[orchestrator] recompute the run-level summary")
    s.add_argument("run_dir")
    s.set_defaults(func=cmd_report)

    op_cli.add_parser(sub)
    return p


def main(argv=None) -> int:
    args = build_parser().parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
