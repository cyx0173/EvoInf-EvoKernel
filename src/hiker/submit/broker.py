"""Submission broker (DESIGN §6.2) -- the only host-side initiator of official evaluations.

The hard reward-hacking boundary: the agent can only drop a commit into the queue; it
cannot touch the evaluation scripts, the timing code, or GPU allocation. ledger/ (including
submissions.csv) and queue/ are **read-only** mounts inside the agent container, so even
"dropping into the queue" has to go through the outbox and be done by the host: on every
poll cycle this thread first runs `outbox.ingest()` (re-checking quota/interval under the
lock before enqueueing), then claims pending tickets for evaluation.
"""

from __future__ import annotations

import concurrent.futures
import pathlib
import subprocess
import threading
import time
import traceback
from typing import List, Optional, Set

from .. import util
from ..bench.adapters.sol_execbench import MODE_FULL, SolExecBenchEvaluator
from ..orchestrator import ledger
from . import outbox, queue as q


def ab_unstable(eval_meta: dict) -> str:
    """Number of workloads **still unstable after the A/B/A/B retest**, written to the
    ledger's `ab_unstable` column.

    Returns an empty string when abab is off (or this evaluation path carries no ab
    metadata) -- empty != 0, do not conflate them: 0 means "measured and stable", empty
    means "not measured at all".

    Why record it: one commit submitted twice scored 20/20 ok both times, yet 0.3176 vs
    0.2368 (**a 34% gap**); result.json said `unstable_after_retest: [6, 12]` and
    `mem_used_mb: 63427` -- the GPU was contended by another experiment and two abab retest
    rounds still did not stabilize, yet the score went into the ledger and was picked up by
    `ledger.best_row()`'s max. So a "jitter-inflated high score" becomes the run's BEST
    **permanently**. The abab verdict used to live only in `evals/<commit>/result.json`,
    which nobody reads one by one during a post-mortem.

    This **only records, it does not adjudicate**: whether to reject / re-evaluate because
    of it is a policy question (it would change gate and quota semantics) left to the
    user; the first step is making the signal visible in submissions.csv.
    """
    ab = eval_meta.get("ab")
    if not isinstance(ab, dict) or not ab.get("enabled"):
        return ""
    return str(len(ab.get("unstable_after_retest") or []))


def eval_out_dir(task_dir: pathlib.Path, commit: str, ticket: str) -> pathlib.Path:
    """Output directory for this official evaluation -- a commit that is **submitted again**
    does not reuse the previous one.

    Observed: a commit was submitted twice in a row (the agent wanted to "roll the dice
    again"), both evaluations wrote into `evals/<commit12>/`, and the second one completely
    overwrote the first one's `detail.csv` / `result.json` / `traces*.jsonl`. As a result
    the **first** row's `detail_csv` in submissions.csv actually pointed at the **second**
    run's details -- the troubleshooting path "to see which shape an evaluation was slow
    on, read evals/<commit>/detail.csv" silently gave the wrong answer. And this is exactly
    the case that most needs a per-workload comparison: the same code scored 9.6% apart
    across two official evaluations (0.3206 vs 0.3513), and finding out where requires both
    detail.csv files.

    The name changes only when the target directory already holds a **completed**
    evaluation (result.json exists), so in the normal case (one evaluation per commit)
    the directory name is unchanged, and old runs' paths, `_checkout_snapshot`'s `.snap-`
    naming and the way the gate reads the ledger are unaffected.
    """
    evals = task_dir / "evals"
    base = evals / (commit[:12] or ticket)
    if not commit or not (base / "result.json").exists():
        return base
    return evals / f"{commit[:12]}-{ticket}"


def _log(run_dir: pathlib.Path, msg: str) -> None:
    line = f"[broker {util.now_iso()}] {msg}"
    print(line, flush=True)
    with util.file_lock(run_dir / "broker.log"), open(run_dir / "broker.log", "a") as f:
        f.write(line + "\n")


class Broker(threading.Thread):
    """Scan every task's pending queue, run official evaluations in parallel, write
    submissions.csv."""

    def __init__(
        self,
        run_dir: pathlib.Path,
        *,
        max_parallel: int = 2,
        policy: str = "LEAST_OCCUPIED",
        poll: float = 3.0,
        eval_timeout: int = 2400,
        ab: Optional[dict] = None,
        gpus: Optional[Set[int]] = None,
        per_workload_timeout: int = 600,
    ):
        super().__init__(name="hiker-broker", daemon=True)
        self.run_dir = pathlib.Path(run_dir)
        self.max_parallel = max_parallel
        self.policy = policy
        self.poll = poll
        self.eval_timeout = eval_timeout
        self.ab = ab
        # sol-execbench --timeout (see plan.eval_per_workload_timeout)
        self.per_workload_timeout = per_workload_timeout
        self.gpus = gpus   # GPU allow-list (run.yaml gpu.gpus); None = all
        self._stop = threading.Event()
        self._inflight = 0
        self._lock = threading.Lock()
        self.evaluator = SolExecBenchEvaluator()

    def stop(self) -> None:
        self._stop.set()

    def _tasks(self) -> List[pathlib.Path]:
        d = self.run_dir / "tasks"
        return sorted(p for p in d.glob("*") if p.is_dir()) if d.is_dir() else []

    def ingest_all(self) -> None:
        """Ingest every task's outbox. A per-task error is only logged; it must not crash the
        intake/evaluation thread."""
        for task_dir in self._tasks():
            try:
                outbox.ingest(task_dir, log=lambda m: _log(self.run_dir, m))
            except Exception:
                _log(self.run_dir,
                     f"{task_dir.name} outbox ingest error:\n{traceback.format_exc()}")

    def drain(self, timeout: float = 1800.0) -> None:
        """Wait until every queue is empty (called at wrap-up)."""
        t0 = time.time()
        while time.time() - t0 < timeout:
            pending = sum(len(q.list_pending(t)) for t in self._tasks())
            with self._lock:
                busy = self._inflight
            if pending == 0 and busy == 0:
                return
            time.sleep(1.0)

    def run(self) -> None:  # pragma: no cover - thread body
        with concurrent.futures.ThreadPoolExecutor(max_workers=self.max_parallel) as pool:
            while not self._stop.is_set():
                self.ingest_all()
                submitted = False
                for task_dir in self._tasks():
                    with self._lock:
                        if self._inflight >= self.max_parallel:
                            break
                    job = q.claim(task_dir)
                    if not job:
                        continue
                    with self._lock:
                        self._inflight += 1
                    pool.submit(self._handle, task_dir, job)
                    submitted = True
                if not submitted:
                    time.sleep(self.poll)

    def _handle(self, task_dir: pathlib.Path, job: dict) -> None:
        ticket = job.get("ticket", "?")
        try:
            self._evaluate(task_dir, job)
        except Exception:
            _log(self.run_dir, f"{task_dir.name} {ticket} broker error:\n{traceback.format_exc()}")
            row = dict(job)
            row.update(eval_status="error", verdict="", ts_eval_end=util.now_iso())
            ledger.append_submission(task_dir, row)
            q.complete(task_dir, ticket, {"status": "error"})
        finally:
            with self._lock:
                self._inflight -= 1

    def _evaluate(self, task_dir: pathlib.Path, job: dict) -> None:
        ticket, commit = job["ticket"], job.get("commit", "")
        out_dir = eval_out_dir(task_dir, commit, ticket)
        ts_start = util.now_iso()
        _log(self.run_dir, f"{task_dir.name} {ticket} commit={commit[:8]} official eval start")

        # official evaluation runs on **that commit's snapshot**, not the live workspace --
        # otherwise agent edits made during evaluation would leak in
        snap = self._checkout_snapshot(task_dir, commit)
        try:
            res = self.evaluator.evaluate(
                snap, mode=MODE_FULL, out_dir=out_dir, policy=self.policy, gpus=self.gpus,
                timeout=self.eval_timeout, ab=self.ab,
                per_workload_timeout=self.per_workload_timeout,
            )
        finally:
            if snap != task_dir:
                subprocess.run(["rm", "-rf", str(snap)], check=False)

        row = {
            "seq": ledger.next_seq(task_dir),
            "ticket": ticket,
            "agent": job.get("agent", ""),
            "commit": commit,
            "commit_ts": job.get("commit_ts", ""),
            "ts_submit": job.get("enqueued_at", ""),
            "ts_eval_start": ts_start,
            "ts_eval_end": util.now_iso(),
            "task_id": job.get("task_id", ""),
            "msg": job.get("msg", ""),
            "n_passed": res.n_passed,
            "n_total": res.n_total,
            "score_mean": f"{res.score_mean:.4f}",
            "latency_geomean_ms": util.fmt(res.latency_geomean_ms),
            "speedup_vs_sol_geomean": util.fmt(res.speedup_vs_sol_geomean, 4),
            "speedup_vs_baseline_geomean": util.fmt(res.speedup_vs_baseline_geomean, 4),
            "metric": res.metric,
            "eval_status": res.status,
            "gpu": res.eval_meta.get("gpu", ""),
            "ab_unstable": ab_unstable(res.eval_meta),
            "verdict": "",
            "is_best": "false",
            "detail_csv": str(out_dir / "detail.csv"),
            "trace_path": str(out_dir / "traces.jsonl"),
        }
        ledger.append_submission(task_dir, row)
        best = ledger.best_row(task_dir)
        q.complete(task_dir, ticket, {
            "status": "DONE",
            "eval_status": res.status,
            "score_mean": res.score_mean,
            "n_passed": res.n_passed,
            "n_total": res.n_total,
            "latency_geomean_ms": res.latency_geomean_ms,
            "speedup_vs_sol_geomean": res.speedup_vs_sol_geomean,
            "speedup_vs_baseline_geomean": res.speedup_vs_baseline_geomean,
            "metric": res.metric,
            "detail_csv": row["detail_csv"],
            "is_best": bool(best and best.get("commit") == commit),
            "error": res.error,
        })
        _log(
            self.run_dir,
            f"{task_dir.name} {ticket} done status={res.status} "
            f"{res.n_passed}/{res.n_total} score={res.score_mean:.4f} "
            f"gpu={res.eval_meta.get('gpu')}"
            # when the evaluator produced no output, include the reason (e.g. a GPU lease
            # timeout) so grepping broker.log finds it
            + (f" error={res.error}" if res.error else ""),
        )

    def _checkout_snapshot(self, task_dir: pathlib.Path, commit: str) -> pathlib.Path:
        return checkout_snapshot(task_dir, commit)


def checkout_snapshot(task_dir: pathlib.Path, commit: str, *,
                      name: Optional[str] = None) -> pathlib.Path:
    """Export the commit to ``evals/<name>`` (default ``.snap-<commit12>``) for evaluation.

    The agent can keep editing the workspace without affecting the evaluation. On export
    failure, returns ``task_dir`` itself (legacy behavior; callers use this to decide
    whether to clean up). The pre-submit selftest of `hiker submit` also goes through here,
    but with a different ``name`` so it does not collide with the broker's snapshot of the
    same commit.
    """
    if not commit:
        return task_dir
    snap = task_dir / "evals" / (name or f".snap-{commit[:12]}")
    subprocess.run(["rm", "-rf", str(snap)], check=False)
    (snap / "submit").mkdir(parents=True, exist_ok=True)
    (snap / "task").mkdir(parents=True, exist_ok=True)
    rc = subprocess.run(
        f"git archive {commit} | tar -x -C {snap / 'submit'}",
        shell=True, cwd=task_dir / "submit", capture_output=True,
    ).returncode
    if rc != 0:
        subprocess.run(["rm", "-rf", str(snap)], check=False)
        return task_dir
    subprocess.run(
        ["cp", str(task_dir / "task" / "manifest.json"), str(snap / "task" / "manifest.json")],
        check=False,
    )
    return snap
