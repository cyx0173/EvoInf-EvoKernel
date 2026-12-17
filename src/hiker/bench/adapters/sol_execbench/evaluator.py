"""Evaluator for SOL-ExecBench (DESIGN §4.5 / §8).

Quick tests: the upstream CLI has **no** workload-subset option (none among all the options
in `sol-execbench --help`), but `--workload <any path>` and `--config` are ready-made levers,
so the submodule stays untouched:
  * subset       -- write the chosen rows into a temporary workload.jsonl
  * light timing -- warmup_runs 3 / iterations 10 / benchmark_reference false

Sampling must **keep the original workload_index**, otherwise it won't line up with the
official CSV (a hard requirement in DESIGN §8).

A/B/A/B live pairing (eval.abab): run the evaluation twice back to back within one GPU
lease; within a single pass each workload is timed as the candidate (B) and then the
reference (A), so two passes give B1 A1 B2 A2. If the two As or the two Bs differ by more
than jitter_tol -> treat it as hardware jitter and retest the whole pair (at most max_retest
rounds); once stable, B is the bb mean. Motivation: when the GPU is contended by external
experiments, the candidate's timing gets stretched on one side only -- live A/B on the same
GPU with the same inputs back to back means contention hits both sides, so the spread of A
reveals it and triggers a retest.

**The live A does not affect scoring**: the scoring baseline is always the benchmark's
pre-recorded value (full rationale in scoring._detail_row -- using the live aa mean as the
baseline once made the seed's score come out at exactly 0.50 by construction).
"""

from __future__ import annotations

import contextlib
import json
import math
import os
import pathlib
import random
import shlex
import shutil
from typing import Any, Dict, List, Optional, Set

from .... import util
from ....gpu_runner import client as gpu
from ...contract import EvalResult, Evaluator
from . import custom_op, kernel_seed, scoring
from .workloads import (
    RefRow,
    load_ref_rows,
    load_workload_file,
    match_trace,
    resolve_lines,
    uuid_map,
)

MODE_FULL = "full"
MODE_QUICK_HEAD = "quick_head25"
MODE_QUICK_RANDOM = "quick_random"

QUICK_CONFIG = {
    "warmup_runs": 3,
    "iterations": 10,
    "lock_clocks": False,
    "benchmark_reference": False,
    "seed": 200,
}

# Default parameters for A/B/A/B live pairing (overridable in run.yaml's eval section)
AB_DEFAULTS = {
    "enabled": False,
    "bb": False,          # run only the **candidate** twice, no live reference timing (see below)
    "jitter_tol": 0.15,   # two As or two Bs differing by more than 15% -> hardware jitter
    "max_retest": 2,      # max rounds of whole-pair retests for jittery workloads
}


def _trace_ok(t: Optional[Dict[str, Any]]) -> bool:
    if not t:
        return False
    ev = t.get("evaluation") or {}
    lat = (ev.get("performance") or {}).get("latency_ms")
    return ev.get("status") == "PASSED" and lat is not None and lat > 0


def _lat(t: Dict[str, Any]) -> float:
    return (t["evaluation"]["performance"] or {}).get("latency_ms") or 0.0


def _ref_lat(t: Dict[str, Any]) -> float:
    return (t["evaluation"]["performance"] or {}).get("reference_latency_ms") or 0.0


def _spread(x1: float, x2: float) -> float:
    lo = min(x1, x2)
    return abs(x1 - x2) / lo if lo > 0 else 0.0


def select_subset(
    n: int, *, mode: str, fraction: float = 0.25, seed: Optional[int] = None
) -> List[int]:
    """Return row numbers (0-based) of workload.jsonl."""
    if mode == MODE_FULL:
        return list(range(n))
    k = max(1, math.ceil(n * fraction))
    if mode == MODE_QUICK_HEAD:
        return list(range(k))
    rng = random.Random(seed)
    return sorted(rng.sample(range(n), k))


class SolExecBenchEvaluator(Evaluator):
    def __init__(self, repo: Optional[pathlib.Path] = None):
        self.repo = pathlib.Path(repo or util.bench_repo())

    # ---- staging: patch hf_id + write the workload subset ----
    def _stage(
        self, pdir: pathlib.Path, lines: Optional[List[int]], dest: pathlib.Path
    ) -> Optional[pathlib.Path]:
        """A writable copy of the problem directory.

        Placing it under out_dir (not /tmp) is deliberate: a selftest may be started by the
        **agent inside its container**, while the actual run happens in another short-lived
        container started by the host -- the run dir is the only ground both sides can see.
        Writing to /tmp would show up as "directory does not exist" on the other side.
        """
        definition = json.loads((pdir / "definition.json").read_text())
        need_patch = definition.get("hf_id") == ""
        if not need_patch and lines is None:
            return None
        shutil.rmtree(dest, ignore_errors=True)
        shutil.copytree(pdir, dest, ignore=shutil.ignore_patterns("__pycache__"))
        if need_patch:
            # FlashInfer-Bench's hf_id="" fails pydantic validation (the repo is read-only,
            # so patch a copy)
            definition["hf_id"] = None
            (dest / "definition.json").write_text(json.dumps(definition, indent=4))
        if lines is not None:
            all_lines = load_workload_file(pdir)
            with open(dest / "workload.jsonl", "w") as f:
                for i in lines:
                    f.write(json.dumps(all_lines[i]) + "\n")
        return dest

    # ---- a single bench command ----
    def _bench_cmd(self, problem: pathlib.Path, task_dir: pathlib.Path,
                   config: pathlib.Path, per_workload_timeout: int,
                   traces_out: pathlib.Path, script: Optional[pathlib.Path] = None,
                   solution: Optional[pathlib.Path] = None) -> List[str]:
        """The evaluation command. ``script`` = a custom op's eval.py (same command-line
        contract as sol-execbench, see docs/custom_ops.md); None = stock sol-execbench."""
        head = ["python3", str(script), str(problem)] if script else ["sol-execbench",
                                                                     str(problem)]
        return [
            *head,
            "--solution", str(solution or task_dir / "submit" / "solution.json"),
            "--config", str(config),
            "--timeout", str(per_workload_timeout),
            "-o", str(traces_out),
        ]

    @staticmethod
    def _eval_script(manifest: Dict[str, Any], pdir: pathlib.Path) -> Optional[pathlib.Path]:
        """A custom op's eval.py. Always the task's read-only copy, never the staged copy
        under out_dir (which the agent can write to)."""
        if (manifest.get("bench") or {}).get("kind") != "custom":
            return None
        script = pdir / "eval.py"
        return script if script.is_file() else None

    @staticmethod
    def _read_traces(path: pathlib.Path) -> List[Dict[str, Any]]:
        if not path.exists():
            return []
        with open(path) as f:
            return [json.loads(line) for line in f if line.strip()]

    def evaluate(
        self,
        task_dir: pathlib.Path,
        *,
        mode: str = MODE_FULL,
        subset: Optional[List[int]] = None,
        out_dir: Optional[pathlib.Path] = None,
        fraction: float = 0.25,
        seed: Optional[int] = None,
        policy: str = gpu.gpolicy.LEAST_OCCUPIED,
        timeout: int = 1800,
        per_workload_timeout: int = 600,
        gpu_wait_timeout: float = 3600.0,
        ab: Optional[Dict[str, Any]] = None,
        gpus: Optional[Set[int]] = None,
    ) -> EvalResult:
        task_dir = pathlib.Path(task_dir).resolve()
        manifest = util.read_json(task_dir / "task" / "manifest.json", {})
        task_id = manifest.get("task_id") or task_dir.name
        op = task_id.split("/", 1)[1]
        pdir = pathlib.Path(manifest.get("bench", {}).get("problem_dir") or "")
        out_dir = pathlib.Path(out_dir or task_dir / "evals" / "adhoc").resolve()
        out_dir.mkdir(parents=True, exist_ok=True)

        ab_cfg = dict(AB_DEFAULTS)
        ab_cfg.update(ab or {})
        ab_on = bool(ab_cfg.get("enabled"))
        # bb mode: still two back-to-back passes on the same GPU and lease (jitter detection
        # as before), but **no live reference timing**. Scoring only uses the pre-recorded
        # baseline anyway (the live A is diagnostic only), so the scoring rules are unchanged;
        # we only lose the reference_latency_ms / speedup_vs_reference diagnostic columns.
        # Meant for tasks with an extremely slow torch reference (FIB's gqa/mla: one reference
        # pass takes over ten minutes; in practice 6 of 9 such tasks had their seed eval stall
        # on the reference).
        bb_only = ab_on and bool(ab_cfg.get("bb"))

        script = self._eval_script(manifest, pdir)
        if (manifest.get("bench") or {}).get("kind") == "custom":
            measured = None
            if custom_op.missing_baselines(pdir, task_dir):
                measured = self.prepare_baseline(
                    task_dir, policy=policy, timeout=timeout,
                    per_workload_timeout=per_workload_timeout,
                    gpu_wait_timeout=gpu_wait_timeout, gpus=gpus)
            ref_rows = custom_op.ref_rows(pdir, task_dir, measured)
        else:
            ref_rows = load_ref_rows(op)
        n_lines = len(load_workload_file(pdir))
        lines = subset if subset is not None else select_subset(
            n_lines, mode=mode, fraction=fraction, seed=seed
        )
        full = len(lines) == n_lines and mode == MODE_FULL

        # row number -> original workload_index (keep the original numbering; hard
        # requirement in §8)
        all_wl = load_workload_file(pdir)
        expected: List[RefRow] = resolve_lines(ref_rows, all_wl, lines)
        by_uuid = uuid_map(all_wl, lines, expected)
        util.write_json(
            out_dir / "subset.json",
            {"mode": mode, "seed": seed, "fraction": fraction, "abab": ab_on, "bb": bb_only,
             "lines": lines, "workload_index": [r.workload_index for r in expected]},
        )

        stage = self._stage(pdir, None if full else lines, out_dir / "problem")
        problem = stage or pdir
        # The timing config is an experiment parameter of this repo, not of the benchmark:
        # the master copy lives under this repo's data/ (the bench repo's main only has an
        # .example). Each evaluation **copies the effective config into out_dir** -- out_dir
        # is always mounted into the short-lived exec container, while this repo itself is
        # not on its mount allowlist; as a bonus, "which timing settings were used" is kept
        # permanently alongside the eval.
        config = out_dir / "bench_config.json"
        if mode == MODE_FULL:
            src = self._full_config_src()
            if bb_only:  # the full config times the reference by default; turn it off
                fc = util.read_json(src, {}) or {}
                fc["benchmark_reference"] = False
                util.write_json(config, fc)
            else:
                shutil.copyfile(src, config)
        else:
            config = out_dir / "quick_config.json"
            qc = dict(QUICK_CONFIG)
            if ab_on and not bb_only:
                # A/B pairing must time the reference live, otherwise there is no A to compare
                qc["benchmark_reference"] = True
            util.write_json(config, qc)

        run_kw = {
            "cwd": task_dir, "timeout": timeout, "policy": policy,
            "wait_timeout": gpu_wait_timeout,
            "env": {"SOLEXECBENCH_CACHE_PATH": "/root/.cache/sol_execbench"},
            # the broker evaluates a git snapshot, so cwd and the output dir may be in
            # different trees
            "extra_mounts": [out_dir, task_dir, pdir.parent],
            # Evaluation always uses the eval image (CuTe DSL 4.4.2 = the official stack);
            # selftest / submit / seed / `hiker eval` all go through here. Stated explicitly
            # rather than relying on gpu_run's default.
            "purpose": gpu.runner.PURPOSE_EVAL,
            # allowed GPUs: passed in by the launcher from run.yaml `gpu.gpus`; gpu_run does
            # not send it over the socket
            "allow_gpus": gpus,
        }

        traces_path = out_dir / "traces.jsonl"
        traces_path.unlink(missing_ok=True)

        if not ab_on:
            cmd = self._bench_cmd(problem, task_dir, config, per_workload_timeout, traces_path,
                                  script)
            # The stage dir is kept in out_dir: when reproducing a problem you can see the exact
            # definition.json / workload.jsonl that were fed in -- the most common root cause of
            # "the scores don't match".
            res = gpu.gpu_run(cmd, stdout_path=out_dir / "eval.log", **run_kw)
            traces = self._read_traces(traces_path)
            ab_map: Optional[Dict[int, Dict[str, Any]]] = None
            ab_meta: Dict[str, Any] = {}
        else:
            res, traces, ab_map, ab_meta = self._ab_evaluate(
                task_dir, pdir, problem, config, out_dir, expected, lines,
                per_workload_timeout, ab_cfg, run_kw, by_uuid, script,
            )
            with open(traces_path, "w") as f:
                for t in traces:
                    f.write(json.dumps(t) + "\n")

        meta = {
            "gpu": res.gpu,
            "duration_s": round(res.duration_s, 1),
            "waited_s": round(res.waited_s, 1),
            "rc": res.rc,
            "timed_out": res.timed_out,
            "gpu_snapshot": res.gpu_snapshot,
            "n_requested": len(lines),
            "purpose": res.purpose,
            "image": res.image,
        }
        if ab_on:
            meta["ab"] = ab_meta
        if res.error:
            meta["gpu_run_error"] = res.error

        result = scoring.score(
            ref_rows, expected, traces,
            mode=mode, detail_csv=out_dir / "detail.csv", eval_meta=meta, eval_rc=res.rc,
            ab=ab_map, by_uuid=by_uuid,
        )
        if res.rc != 0 and result.status == "ok":
            result.status = "partial_fail"
        if not traces:
            result.error = (f"evaluator produced no output (rc={res.rc}) -- "
                            f"see {out_dir / 'eval.log'}")
            if res.error:
                # When it never got a GPU (lease wait timed out rc=124 / rejected by the daemon
                # rc=126) eval.log doesn't exist at all and the real reason is only here; without
                # it, rc=124 would read as "the kernel timed out"
                result.error += f"; gpu_run: {res.error}"
        util.write_json(out_dir / "result.json", result.to_json())
        return result

    # ---- custom ops: one-time baseline measurement ----
    def prepare_baseline(
        self,
        task_dir: pathlib.Path,
        *,
        policy: str = gpu.gpolicy.LEAST_OCCUPIED,
        timeout: int = 1800,
        per_workload_timeout: int = 600,
        gpu_wait_timeout: float = 3600.0,
        gpus: Optional[Set[int]] = None,
    ) -> Optional[Dict[int, tuple]]:
        """Time the baseline implementation of a custom op on every workload that has no
        recorded ``baseline_ms``, and freeze the result in ``task/baseline_measured.csv``.

        The baseline implementation is the op's ``baseline.py`` if it has one, else the torch
        reference (``manifest.bench.baseline_impl`` says which; it is fixed at materialize
        time, so a missing file is an error, never a silent switch of yardstick).
        Measured once and frozen -- not per evaluation -- so every score of the task uses the
        same anchor, like SOL-ExecBench's pre-recorded table.

        Returns ``{workload_index: (baseline_ms, source)}`` for every measured workload (the
        caller can use it even when task/ is read-only, e.g. inside the agent container), or
        None for non-custom tasks. Raises RuntimeError if the baseline fails on any workload.
        """
        task_dir = pathlib.Path(task_dir).resolve()
        manifest = util.read_json(task_dir / "task" / "manifest.json", {})
        bench = manifest.get("bench") or {}
        if bench.get("kind") != "custom":
            return None
        pdir = pathlib.Path(bench["problem_dir"])
        missing = custom_op.missing_baselines(pdir, task_dir)
        measured = custom_op.read_measured(task_dir)
        if not missing:
            return measured

        impl_kind = bench.get("baseline_impl") or custom_op.SRC_REFERENCE
        if impl_kind == custom_op.SRC_BASELINE:
            impl = pathlib.Path(bench.get("baseline_src") or "")
            if not impl.is_file():
                raise RuntimeError(
                    f"custom op baseline: {impl} is not readable here; the baseline is measured "
                    "on the host before the agents start (`hiker run` / `hiker eval`)")

        work = task_dir / "evals" / f".baseline-{int(util.now_ts())}"
        shutil.rmtree(work, ignore_errors=True)
        (work / "submit").mkdir(parents=True)
        kernel_seed.write_seed(pdir, work / "submit", f"{pdir.name}_baseline")
        if impl_kind == custom_op.SRC_BASELINE:
            shutil.copyfile(impl, work / "submit" / "kernel.py")
        lines = [i - 1 for i in missing]
        problem = self._stage(pdir, lines, work / "problem") or (work / "problem")
        # full timing, but only the candidate (= the baseline implementation) is timed
        fc = util.read_json(self._full_config_src(), {}) or {}
        fc["benchmark_reference"] = False
        config = work / "bench_config.json"
        util.write_json(config, fc)
        traces_path = work / "traces.jsonl"
        cmd = self._bench_cmd(problem, work, config, per_workload_timeout, traces_path,
                              self._eval_script(manifest, pdir))
        try:
            res = gpu.gpu_run(
                cmd, stdout_path=work / "eval.log", cwd=task_dir, timeout=timeout,
                policy=policy, wait_timeout=gpu_wait_timeout,
                env={"SOLEXECBENCH_CACHE_PATH": "/root/.cache/sol_execbench"},
                extra_mounts=[work, task_dir, pdir.parent],
                purpose=gpu.runner.PURPOSE_EVAL, allow_gpus=gpus)
        finally:
            # baseline.py is the yardstick, not a hint: don't leave a copy in the task dir
            shutil.rmtree(work / "submit", ignore_errors=True)
        workloads = load_workload_file(pdir)
        uuid2idx = {str(w.get("uuid")): i + 1 for i, w in enumerate(workloads)}
        got: Dict[int, float] = {}
        for t in self._read_traces(traces_path):
            idx = uuid2idx.get(str((t.get("workload") or {}).get("uuid")))
            if idx in missing and _trace_ok(t):
                got[idx] = _lat(t)
        failed = [i for i in missing if i not in got]
        if failed:
            err = f"; {res.error}" if res.error else ""
            raise RuntimeError(
                f"custom op baseline ({impl_kind}) failed on workloads {failed} "
                f"(rc={res.rc}{err}); see {work / 'eval.log'}")
        measured.update({i: (ms, impl_kind) for i, ms in got.items()})
        # read-only task/ (agent container): use the numbers for this evaluation only
        with contextlib.suppress(OSError):
            custom_op.write_measured(task_dir, measured)
        return measured

    def _full_config_src(self) -> pathlib.Path:
        """The full-evaluation timing config (an experiment parameter, not the
        benchmark's): ``$HIKER_BENCH_CONFIG`` or ``<repo>/data/bench_config.json``."""
        src = pathlib.Path(
            os.environ.get("HIKER_BENCH_CONFIG")
            or util.repo_root() / "data" / "bench_config.json"
        )
        return src if src.exists() else self.repo / "bench_config.json"  # legacy layout

    # ---- A/B/A/B live pairing ----
    def _run_pair(self, problem: pathlib.Path, task_dir: pathlib.Path,
                  config: pathlib.Path, per_workload_timeout: int,
                  out_dir: pathlib.Path, tag: str, run_kw: Dict[str, Any],
                  script: Optional[pathlib.Path] = None):
        """Run two full evaluations back to back **within one GPU lease**.

        Putting both passes in a single bash command is deliberate: each gpu_run call queues
        and picks a GPU independently, so running them separately would likely put the second
        pass on a different GPU, and A/B would no longer be a same-hardware comparison.
        Within a single pass sol-execbench times each workload as the candidate (B) and then
        the reference (A), so two back-to-back passes naturally interleave as B1 A1 B2 A2.
        """
        t1 = out_dir / f"traces-{tag}1.jsonl"
        t2 = out_dir / f"traces-{tag}2.jsonl"
        t1.unlink(missing_ok=True)
        t2.unlink(missing_ok=True)
        c1 = shlex.join(self._bench_cmd(problem, task_dir, config, per_workload_timeout, t1,
                                        script))
        c2 = shlex.join(self._bench_cmd(problem, task_dir, config, per_workload_timeout, t2,
                                        script))
        sh = f"{c1}; r1=$?; {c2}; r2=$?; [ \"$r1\" -eq 0 ] && [ \"$r2\" -eq 0 ]"
        res = gpu.gpu_run(["bash", "-c", sh],
                          stdout_path=out_dir / f"eval-{tag}.log", **run_kw)
        return res, self._read_traces(t1), self._read_traces(t2)

    @staticmethod
    def _index_traces(ref_rows: List[RefRow], traces: List[Dict[str, Any]],
                      by_uuid: Optional[Dict[str, RefRow]] = None):
        out: Dict[int, Dict[str, Any]] = {}
        for t in traces:
            out[match_trace(ref_rows, t, by_uuid).workload_index] = t
        return out

    @staticmethod
    def _pair_entry(t1: Optional[Dict], t2: Optional[Dict], tol: float) -> Dict[str, Any]:
        ok1, ok2 = _trace_ok(t1), _trace_ok(t2)
        e: Dict[str, Any] = {"t1": t1, "t2": t2, "ok": ok1 and ok2, "retests": 0}
        if ok1 and ok2:
            b1, b2 = _lat(t1), _lat(t2)
            a1, a2 = _ref_lat(t1), _ref_lat(t2)
            sb = _spread(b1, b2)
            sa = _spread(a1, a2) if a1 > 0 and a2 > 0 else 0.0
            e.update(b1=b1, b2=b2, a1=a1 or None, a2=a2 or None,
                     b_mean=(b1 + b2) / 2,
                     a_mean=((a1 + a2) / 2) if a1 > 0 and a2 > 0 else None,
                     spread_pct=max(sa, sb) * 100,
                     jitter=max(sa, sb) > tol)
        else:
            # one pass passing and the other failing is itself instability -- retest as jitter;
            # both failing is a deterministic failure
            e["jitter"] = ok1 != ok2
        return e

    def _ab_evaluate(self, task_dir, pdir, problem, config, out_dir,
                     expected: List[RefRow], lines: List[int],
                     per_workload_timeout: int, ab_cfg: Dict[str, Any],
                     run_kw: Dict[str, Any],
                     by_uuid: Optional[Dict[str, RefRow]] = None,
                     script: Optional[pathlib.Path] = None):
        tol = float(ab_cfg.get("jitter_tol", 0.15))
        max_retest = int(ab_cfg.get("max_retest", 2))
        idx2line = {r.workload_index: lines[i] for i, r in enumerate(expected)}
        ref_rows_sub = expected  # match() only needs a unique hit within the evaluated set

        res, tr1, tr2 = self._run_pair(problem, task_dir, config, per_workload_timeout,
                                       out_dir, "ab", run_kw, script=script)
        by1 = self._index_traces(ref_rows_sub, tr1, by_uuid)
        by2 = self._index_traces(ref_rows_sub, tr2, by_uuid)
        pairs = {r.workload_index:
                 self._pair_entry(by1.get(r.workload_index), by2.get(r.workload_index), tol)
                 for r in expected}

        rounds = 0
        for rt in range(1, max_retest + 1):
            bad = sorted(i for i, e in pairs.items() if e.get("jitter"))
            if not bad:
                break
            rounds = rt
            retest_lines = [idx2line[i] for i in bad]
            rp = self._stage(pdir, retest_lines, out_dir / f"problem-rt{rt}") \
                or (out_dir / f"problem-rt{rt}")
            rres, rt1, rt2 = self._run_pair(rp, task_dir, config,
                                            per_workload_timeout, out_dir, f"rt{rt}", run_kw,
                                            script=script)
            rby1 = self._index_traces(ref_rows_sub, rt1, by_uuid)
            rby2 = self._index_traces(ref_rows_sub, rt2, by_uuid)
            for i in bad:
                prev = pairs[i]["retests"]
                pairs[i] = self._pair_entry(rby1.get(i), rby2.get(i), tol)
                pairs[i]["retests"] = prev + 1
            if rres.rc != 0 and not rt1 and not rt2:
                break  # this retest round crashed entirely; don't keep spinning

        still = sorted(i for i, e in pairs.items() if e.get("jitter"))
        # still jittery after all retest rounds: keep the last pair as-is so the spread is visible
        # in detail -- don't pretend it is stable
        traces: List[Dict[str, Any]] = []
        ab_map: Dict[int, Dict[str, Any]] = {}
        for r in expected:
            e = pairs[r.workload_index]
            carrier = e["t1"] if e["t1"] is not None else e["t2"]
            if e.get("ok"):
                traces.append(e["t1"])
                ab_map[r.workload_index] = {
                    k: e.get(k) for k in
                    ("a1", "a2", "b1", "b2", "a_mean", "b_mean", "spread_pct", "retests")
                }
            elif carrier is not None:
                # at least one pass failed: count it as a failure (an unstable pass can't be
                # trusted), and keep the failing trace as evidence
                bad_t = e["t1"] if not _trace_ok(e["t1"]) else e["t2"]
                traces.append(bad_t if bad_t is not None else carrier)
                ab_map[r.workload_index] = {
                    "a1": e.get("a1"), "a2": e.get("a2"),
                    "b1": e.get("b1"), "b2": e.get("b2"),
                    "retests": e.get("retests", 0),
                }
        ab_meta = {
            "enabled": True, "jitter_tol": tol, "max_retest": max_retest,
            "retest_rounds": rounds,
            "unstable_after_retest": still,
        }
        return res, traces, ab_map, ab_meta
