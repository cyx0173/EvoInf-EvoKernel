"""Experiment launcher (DESIGN §4.4 / §9 / §12).

Three key differences from the previous run_experiment.sh:
  * the acceptance gate looks at **official scores**, not the md5 of kernel.py (§1.1)
  * the circuit-breaker counter lives in state.json and **survives restarts** (§1.2)
  * no grepping of flow-internal logs; a flow speaks only through flow_result.json (§1.4)
"""

from __future__ import annotations

import concurrent.futures
import contextlib
import importlib.util
import os
import pathlib
import re
import signal
import time
import traceback
from typing import Any, Dict, List, Optional

from .. import util
from ..bench.adapters.sol_execbench import (
    MODE_FULL,
    SolExecBenchEvaluator,
    SolExecBenchProvider,
    custom_op,
)
from ..flow import vcs
from ..flow.base import Flow, TaskHandle, build_agents
from ..gpu_runner import policy as gpolicy, runner as gpu_runner
from ..infra.container import ContainerManager
from ..submit.broker import Broker
from . import gate, ledger, plan as planmod
from .state import RunState


def _log(run_dir: pathlib.Path, msg: str) -> None:
    line = f"[launcher {util.now_iso()}] {msg}"
    print(line, flush=True)
    with util.file_lock(run_dir / "launcher.log"), open(run_dir / "launcher.log", "a") as f:
        f.write(line + "\n")


def load_flow(flow_name: str, cfg: Dict[str, Any]) -> Flow:
    # flow_name may be a nested path (ralph_loop_variants/cute-only); used as-is for the dir
    flow_dir = pathlib.Path(cfg.get("dir") or (util.repo_root() / "flows" / flow_name))
    path = flow_dir / "flow.py"
    if not path.exists():
        raise FileNotFoundError(f"flow '{flow_name}' is missing {path}")
    # replace / - . in the module name with _: importlib treats a dotted name as a package path
    spec = importlib.util.spec_from_file_location(
        "hiker_flow_" + re.sub(r"\W", "_", flow_name), path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    classes = [
        v for v in vars(mod).values()
        if isinstance(v, type) and issubclass(v, Flow) and v is not Flow
    ]
    if not classes:
        raise TypeError(f"no Flow subclass in {path}")
    return classes[0](cfg, flow_dir)


class Launcher:
    def __init__(self, run_dir: pathlib.Path):
        self.plan = planmod.load(run_dir)
        self.run_dir = self.plan.run_dir
        self.state = RunState(self.run_dir)
        self.provider = SolExecBenchProvider()
        self.evaluator = SolExecBenchEvaluator()
        self.broker: Optional[Broker] = None
        self.container: Optional[ContainerManager] = None
        self.container_name: Optional[str] = None
        self._stopping = False

    # ---- signal cleanup ----
    def emergency_cleanup(self, why: str) -> None:
        """Destroy the container + stop the broker, best-effort merge the ledgers. Runs only
        once (a second signal goes straight to the hard exit).

        Why `finally` alone is not enough: **SIGTERM's default action terminates the
        process outright, and `finally` never runs** -- after a `kill <launcher>`, both run
        containers were left orphaned with their agents still burning tokens, and had to be
        cleaned up by hand with `docker rm -f`.
        """
        if self._stopping:
            return
        self._stopping = True
        _log(self.run_dir, f"received {why}, starting cleanup: "
                           f"destroying this run's container + stopping broker")
        try:
            if self.container is not None:
                self.container.destroy()
        except Exception:
            _log(self.run_dir, f"failed to destroy container (run docker rm -f by hand):\n"
                               f"{traceback.format_exc()}")
        try:
            if self.broker is not None:
                self.broker.stop()
        except Exception:
            _log(self.run_dir, f"failed to stop broker:\n{traceback.format_exc()}")
        with contextlib.suppress(Exception):    # a failed ledger merge must not hold up cleanup
            ledger.merge_run_ledger(self.run_dir)
        _log(self.run_dir, "cleanup done")

    def _install_signal_handlers(self) -> None:
        """Turn SIGTERM/SIGINT into "clean up, then hard exit".

        `os._exit` rather than raising: worker threads may be stuck inside a long agent
        round, and a normal exit would wait on ThreadPoolExecutor.shutdown(wait=True) --
        you press stop and it does not stop. Once the container is destroyed every agent in
        it is gone, so keeping the threads around is pointless.
        """
        def _handler(signum, _frame):
            self.emergency_cleanup(f"signal {signal.Signals(signum).name}")
            os._exit(130)

        for sig in (signal.SIGTERM, signal.SIGINT):
            # signals cannot be installed off the main thread (embedded use); ignore it,
            # it must not crash the run
            with contextlib.suppress(ValueError, OSError):
                signal.signal(sig, _handler)

    def _needs_container(self) -> bool:
        """A per-run container is needed if any agent uses a real driver (not script).

        Pure script smoke tests run on the host without a container; with
        HIKER_REUSE_CONTAINER set, an existing container is reused (debugging) and none is
        created.
        """
        if os.environ.get("HIKER_REUSE_CONTAINER"):
            return False
        agents = self.plan.flow_cfg.get("agents") or []
        defaults = self.plan.flow_cfg.get("agent_defaults") or {}
        for ag in agents:
            driver = (ag or {}).get("driver") or defaults.get("driver") or "claude"
            if driver != "script":
                return True
        return False

    def _container_for(self, flow_cfg: Dict[str, Any]) -> Dict[str, Any]:
        """Inject the per-run container name into flow_cfg's agent_defaults (overriding any
        static value in run.yaml).

        If HIKER_REUSE_CONTAINER is set it is used as the container name (debug reuse);
        otherwise the container this run created.
        """
        name = os.environ.get("HIKER_REUSE_CONTAINER") or self.container_name
        if not name:
            return flow_cfg
        ad = dict(flow_cfg.get("agent_defaults") or {})
        ad["container"] = name
        flow_cfg = dict(flow_cfg)
        flow_cfg["agent_defaults"] = ad
        return flow_cfg

    # ---- preparation ----
    def prepare_task(self, tp: planmod.TaskPlan) -> pathlib.Path:
        d = self.run_dir / "tasks" / tp.dir_name
        self.provider.materialize(
            tp.task_id, d,
            budget_seconds=tp.budget_seconds,
            submit_policy=self.plan.submit_policy,
        )
        vcs.init_repo(d / "submit", msg="seed: reference-derived baseline")
        meta = util.read_json(d / "meta.json", {}) or {}
        meta.setdefault("task_id", tp.task_id)
        meta.setdefault("attempts", 0)
        util.write_json(d / "meta.json", meta)
        return d

    def prepare_baseline(self, task_dir: pathlib.Path) -> None:
        """Measure a custom op's baseline (no-op for SOL-ExecBench tasks and for custom ops
        whose baseline is recorded or already measured)."""
        bench = (util.read_json(task_dir / "task" / "manifest.json", {}) or {}).get("bench") or {}
        if bench.get("kind") != "custom":
            return
        _log(self.run_dir, f"{task_dir.name} custom op: metric={bench.get('metric')} "
                           f"baseline={bench.get('baseline_impl')} "
                           f"evaluator={bench.get('evaluator')}")
        measured = self.evaluator.prepare_baseline(
            task_dir, policy=self.plan.gpu_policy, gpus=self.plan.gpu_gpus,
            per_workload_timeout=self.plan.eval_per_workload_timeout,
            timeout=int(self.plan.cfg.get("eval_timeout", 1800)))
        if measured:
            _log(self.run_dir, f"{task_dir.name} baseline frozen for {len(measured)} workloads "
                               f"in task/{custom_op.MEASURED_CSV}")

    def seed_eval(self, task_dir: pathlib.Path) -> None:
        """Run one official evaluation on the seed commit as seq=0 of submissions.csv --
        the gate's initial reference point."""
        if ledger.submissions(task_dir):
            return
        commit = vcs.head(task_dir / "submit") or ""
        out = task_dir / "evals" / (commit[:12] or "seed")
        _log(self.run_dir, f"{task_dir.name} seed eval commit={commit[:8]}")
        res = self.evaluator.evaluate(
            task_dir, mode=MODE_FULL, out_dir=out, policy=self.plan.gpu_policy,
            ab=self.plan.eval_ab, gpus=self.plan.gpu_gpus,
            per_workload_timeout=self.plan.eval_per_workload_timeout,
            # same limit as the broker; without eval_timeout keep the evaluator default of 1800
            timeout=int(self.plan.cfg.get("eval_timeout", 1800)),
        )
        ledger.append_submission(task_dir, {
            "seq": 0, "ticket": "seed", "agent": "seed", "commit": commit,
            "commit_ts": vcs.commit_time(task_dir / "submit", commit),
            "ts_submit": util.now_iso(), "ts_eval_start": util.now_iso(),
            "ts_eval_end": util.now_iso(),
            "task_id": util.read_json(task_dir / "task" / "manifest.json", {}).get("task_id", ""),
            "msg": "seed (reference-derived baseline)",
            "n_passed": res.n_passed, "n_total": res.n_total,
            "score_mean": f"{res.score_mean:.4f}",
            "latency_geomean_ms": util.fmt(res.latency_geomean_ms),
            "speedup_vs_sol_geomean": util.fmt(res.speedup_vs_sol_geomean, 4),
            "speedup_vs_baseline_geomean": util.fmt(res.speedup_vs_baseline_geomean, 4),
            "metric": res.metric,
            "eval_status": res.status, "gpu": res.eval_meta.get("gpu", ""),
            "verdict": "", "is_best": "false",
            "detail_csv": str(out / "detail.csv"), "trace_path": str(out / "traces.jsonl"),
        })
        _log(self.run_dir,
             f"{task_dir.name} seed score {res.score_mean:.4f} ({res.n_passed}/{res.n_total})"
             + (f" error={res.error}" if res.error else ""))

    # ---- single task ----
    def run_task(self, tp: planmod.TaskPlan) -> Dict[str, Any]:
        if self.state.aborted:
            return {"task_id": tp.task_id, "skipped": "run aborted (circuit breaker)"}
        task_dir = self.run_dir / "tasks" / tp.dir_name
        meta = util.read_json(task_dir / "meta.json", {}) or {}
        if meta.get("verdict") in gate.TERMINAL:
            _log(self.run_dir, f"skip ({meta['verdict']}) {tp.task_id}")
            return {"task_id": tp.task_id, "skipped": meta["verdict"]}

        t0 = time.time()
        attempt = self.state.bump_attempt(tp.task_id)
        baseline = ledger.best_score(task_dir)
        _log(self.run_dir,
             f"---- {tp.task_id} attempt={attempt} flow={self.plan.flow_name} "
             f"budget={util.human_secs(tp.budget_seconds)} baseline={baseline}")

        flow_cfg = self._container_for(dict(self.plan.flow_cfg))
        flow = load_flow(self.plan.flow_name, flow_cfg)
        agents = build_agents(flow_cfg.get("agents"), defaults=flow_cfg.get("agent_defaults"))
        task = TaskHandle(task_dir, agents=agents, budget_seconds=tp.budget_seconds,
                          flow_dir=flow.flow_dir)
        try:
            flow.run(task)
        except Exception:
            task.log(f"flow error:\n{traceback.format_exc()}")
            task.finish("crashed")

        extra = {}
        if hasattr(task, "_solo_tail_seconds"):
            extra["solo_tail_seconds"] = task._solo_tail_seconds
        # extra fields a flow wants in flow_result.json hang off task.flow_extra
        # (e.g. ralph_loop_staged's stage history)
        extra.update(getattr(task, "flow_extra", None) or {})
        fr = task.flow_result(self.plan.flow_name, extra)
        util.write_json(task_dir / "flow_result.json", fr)

        # submissions may still be in flight after the flow ends; wait until they hit the
        # ledger before gating
        if self.broker:
            self.broker.drain(timeout=float(self.plan.cfg.get("drain_timeout", 1800)))

        d = gate.decide(task_dir, fr, eps=float(self.plan.gate_cfg.get("eps", 0.005)),
                        baseline_score=baseline)
        self._apply(task_dir, d)

        meta.update({
            "task_id": tp.task_id, "attempts": attempt, "verdict": d.verdict,
            "reason": d.reason, "best_score": d.best_score, "best_commit": d.best_commit,
            "exit_reason": fr["exit_reason"], "wall_secs": round(time.time() - t0, 1),
            "flow": self.plan.flow_name, "state_bytes": fr.get("state_bytes"),
            "updated_at": util.now_iso(),
        })
        util.write_json(task_dir / "meta.json", meta)

        st = self.state.record_verdict(
            tp.task_id, d.verdict, dead=d.dead,
            max_dead=int(self.plan.gate_cfg.get("max_dead_ops", 3)),
        )
        _log(self.run_dir, f"{tp.task_id} verdict={d.verdict} - {d.reason} "
                           f"(dead_streak={st.get('dead_streak')})")
        if st.get("aborted"):
            _log(self.run_dir, f"ABORT: {st.get('abort_reason')}")
        return {"task_id": tp.task_id, "verdict": d.verdict, "reason": d.reason}

    def _apply(self, task_dir: pathlib.Path, d: gate.Decision) -> None:
        repo = task_dir / "submit"
        if d.verdict == gate.REGRESSED and d.rollback_to:
            _log(self.run_dir,
                 f"{task_dir.name} rolling back to historical best {d.rollback_to[:8]}")
            vcs.checkout(repo, d.rollback_to)
            vcs.commit_all(repo, f"gate: rollback to best {d.rollback_to[:8]}")
        if d.best_commit:
            vcs.tag(repo, "best", d.best_commit)

    # ---- whole run ----
    def run(self) -> List[Dict[str, Any]]:
        _log(self.run_dir, f"==== run start flow={self.plan.flow_name} "
                           f"tasks={len(self.plan.tasks)} parallel="
                           f"{self.plan.parallel_tasks}/{self.plan.parallel_evals}")
        # evaluation (seed / broker) starts exec containers directly from this process,
        # so the image is determined by this process's environment
        _log(self.run_dir,
             f"images eval={gpu_runner.eval_image()} agent={gpu_runner.agent_image()}")
        # host-side evaluation (seed / broker) picks GPUs directly in this process, limited
        # to run.yaml gpu.gpus; agent selftest / gpu-run go through hiker-gpud, limited by
        # the --gpus gpud was started with.
        _log(self.run_dir,
             f"GPU allow-list (seed / official eval) {gpolicy.describe(self.plan.gpu_gpus)}")
        _log(self.run_dir, "shared memory (memory_sharing) "
                           + ("on: claude shares repo-root shared-memory/"
                              if self.plan.memory_sharing
                              else "off: per-task memory, repo-root shared-memory/ not mounted"))
        legacy = gpu_runner.legacy_env_warning()
        if legacy:
            _log(self.run_dir, f"WARNING: {legacy}")
        if not util.is_conventional_run_name(self.run_dir.name, self.plan.flow_name):
            _log(self.run_dir,
                 f"WARNING: run directory name {self.run_dir.name!r} does not follow "
                 f"the naming convention "
                 f"yymmdd-hhmmss-{util.run_id_flow(self.plan.flow_name)}[-slug]"
                 f" (`hiker new {self.plan.flow_name} [--slug ...]` "
                 f"generates a conforming name; safe to ignore when rerunning an old directory)")
        planmod.write_plan(self.plan)
        if self.state.aborted:
            _log(self.run_dir, f"run is aborted (circuit breaker): {self.state.abort_reason()}; "
                               f"after fixing, remove the aborted field from state.json and rerun")
            return []

        self.broker = Broker(self.run_dir, max_parallel=self.plan.parallel_evals,
                             policy=self.plan.gpu_policy, gpus=self.plan.gpu_gpus,
                             eval_timeout=int(self.plan.cfg.get("eval_timeout", 2400)),
                             ab=self.plan.eval_ab,
                             per_workload_timeout=self.plan.eval_per_workload_timeout)
        self.broker.start()

        self._install_signal_handlers()

        try:
            # task directories must exist before the container: it overlays each task's
            # ledger/ queue/ task/ as read-only mounts, and a mount source that does not exist
            # at docker run time cannot be mounted (container.protected_paths).
            dirs = [self.prepare_task(tp) for tp in self.plan.tasks]
            # Custom ops: time the baseline once, on the host, before any agent exists - the
            # copy of baseline.py used for timing must never be visible to an agent. A broken
            # baseline is a task-definition error, so it stops the run here.
            with concurrent.futures.ThreadPoolExecutor(
                    max_workers=self.plan.parallel_evals) as ex:
                list(ex.map(self.prepare_baseline, dirs))
            # per-run agent container: created at run start, destroyed at the end (including
            # errors / kill). Not created for pure script smoke tests.
            if self._needs_container():
                self.container = ContainerManager(
                    self.run_dir, lab=util.repo_root(),
                    log=lambda m: _log(self.run_dir, m),
                    memory_sharing=self.plan.memory_sharing)
                self.container.create()
                self.container_name = self.container.name
            if self.plan.cfg.get("seed_eval", True):
                with concurrent.futures.ThreadPoolExecutor(
                        max_workers=self.plan.parallel_evals) as ex:
                    list(ex.map(self.seed_eval, dirs))

            results: List[Dict[str, Any]] = []
            with concurrent.futures.ThreadPoolExecutor(max_workers=self.plan.parallel_tasks) as ex:
                futs = {ex.submit(self.run_task, tp): tp for tp in self.plan.tasks}
                for fut in concurrent.futures.as_completed(futs):
                    try:
                        results.append(fut.result())
                    except Exception:
                        tp = futs[fut]
                        _log(self.run_dir,
                             f"{tp.task_id} launcher error:\n{traceback.format_exc()}")
                        results.append({"task_id": tp.task_id, "verdict": "ERROR"})

            self.broker.drain(timeout=600)
        finally:
            self.broker.stop()
            if self.container is not None:
                self.container.destroy()
        summary = ledger.merge_run_ledger(self.run_dir)
        _log(self.run_dir, f"==== run end, summary {self.run_dir / 'summary.tsv'}")
        for s in summary:
            _log(self.run_dir,
                 f"  {s['task_id']:<50} {s['verdict']:<20} score={s['score_mean']} "
                 f"({s['n_passed']}/{s['n_total']}) subs={s['submissions']}")
        return results
