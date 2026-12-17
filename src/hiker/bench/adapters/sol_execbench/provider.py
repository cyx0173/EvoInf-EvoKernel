"""TaskProvider for SOL-ExecBench (DESIGN §5.5 / §11.1)."""

from __future__ import annotations

import json
import pathlib
import re
from typing import Any, Dict, List, Optional

from .... import util
from ....gpu_runner import accel
from ...contract import TaskProvider
from . import custom_op, kernel_seed
from .workloads import load_ref_rows

SCORING_SOL = """Each workload has a baseline latency and a SOL (speed-of-light, theoretical limit)
latency{baseline_note}:

```
sol_score = (baseline_ms - sol_ms) / ((your_ms - sol_ms) + (baseline_ms - sol_ms))
```

On par with baseline = **0.5**, reaching SOL = **1.0**, failure = **0**.
Kernel score = arithmetic mean over all workloads; overall latency = geometric mean over the
passing ones.
**Get every workload PASSED first, then push latency down -- one failing workload costs far
more than being a bit slow.**"""

SCORING_SPEEDUP = """This task has no speed-of-light times, so it is scored by **speedup over the
baseline**{baseline_note}:

```
speedup = baseline_ms / your_ms        (per workload; failure = 0)
```

On par with baseline = **1.0**; higher is better. Kernel score = arithmetic mean of the
per-workload speedups (failures count as 0); overall latency = geometric mean over the passing
ones.
**Get every workload PASSED first, then push latency down -- one failing workload costs far
more than being a bit slow.**"""

#: How the baseline was obtained, for the SPEC scoring section.
BASELINE_NOTES = {
    "csv": " (pre-recorded by the benchmark)",
    custom_op.SRC_RECORDED: " (pre-recorded by the task author)",
    custom_op.SRC_BASELINE: (" (the task author's baseline implementation, timed once on this "
                             "machine before you started; its source is not shown to you)"),
    custom_op.SRC_REFERENCE: (" (the torch reference, timed once on this machine before you "
                              "started -- the starting kernel is roughly on par with it)"),
}

SPEC_TEMPLATE = """# Task: optimize GPU kernel `{task_id}`

Make this task's kernel as fast as possible: **the lower the latency of every workload, the
better**, while passing the numerical correctness check on all workloads.

A host scheduler controls your rounds and GPU access. Read the built-in
`hiker-framework` skill before your first Hiker command. If your CLI does not list it,
open `$HIKER_ROOT/skills/hiker-framework/SKILL.md`. Check the round prompt for your
deadline and leave any handoff notes it requests before the process ends.

## Problem

- Definition: `{problem_dir}/definition.json` (input/output tensors and axes)
- Reference implementation: `{problem_dir}/reference.py` (the source of truth for correctness)
- Workload list: `{problem_dir}/workload.jsonl` ({n_workloads} shape combinations)
- Description: {description}

## Deliverable

Keep `solution.json` and the source files it names in `{submit_dir}`.
Follow the round prompt's language, target and file requirements.

- The default Python solution uses a self-contained `kernel.py` with a top-level
  `run(...)`. Match the input order in `definition.json`.
- Fresh tasks normally start from the reference. Check the actual files and git
  history for an existing solution or a handoff from another round.
- When switching language, update `spec.entry_point` (for example `kernel.cu::run`),
  `languages`, `dependencies`, `destination_passing_style` and the source list.
  See `{repo}/examples/<language>/` and `{repo}/docs/solution.md`.

## Scoring

{scoring}
## Self-test and submission (important)

You have two channels with different authority:

| Command | What it is | Properties |
|---|---|---|
| `hiker selftest` | **self-test**, run by you | non-authoritative, run often, climbing signal |
| `hiker submit -m "note"` | **submission** (official eval) | authoritative, quota, async |
| `hiker status [ticket]` | query submission results / view quota and history | |

- Quick tests: `hiker selftest --quick` (fixed first 25% of workloads, comparable across
  rounds) or `hiker selftest --random 0.25` (random 25%, to check you are not overfitting to
  the first 25%).
- **Only `hiker submit` scores count.** Submission quota is limited ({max_submissions}
  submissions, minimum interval {min_interval_seconds}s); don't use it as a debugging tool.
- `hiker submit` commits the workspace, then waits for a mandatory snapshot pre-check
  (quick by default) and host confirmation. Allow time for the GPU queue. A failed
  pre-check returns rc=6 without spending quota. After you receive a ticket, the
  official evaluation runs asynchronously. Keep working and check `hiker status <ticket>`.
- See `hiker submit --help` and `hiker status --help` for options.

## Environment and hard rules

- The repo `{repo}` is **read-only; do not modify it** (including data/, src/, solutions/).
  The only writable places are `{task_dir}` (your workspace) and `/tmp` (scratch).
- Local GPU: **{gpu_desc}**. The target_hardware in `definition.json` is only the machine the
  benchmark's baseline was recorded on; evaluation runs on this machine --
  **optimize for {gpu_arch}**. {gpu_note}
- Request GPU time with `hiker selftest` or `hiker gpu-run -o $PWD/out.txt <cmd>`.
  The workspace has no GPU. Keep profiling jobs short so other agents get a turn.
- The evaluation framework has reward-hack detection (timing tampering, stream injection and
  monkey-patching are all judged FAILED); don't take shortcuts, optimize the kernel itself.

## Optional helper skills

Use these if installed. If a skill is missing, continue with the available tools.

- `KernelWiki` covers Hopper and Blackwell kernel techniques and real implementations.
- `ncu-report-skill` helps diagnose bottlenecks with Nsight Compute.
  Collect with `hiker gpu-run -o $PWD/out.txt ncu ...`. If performance counters
  are unavailable, use timing comparisons.
- `iket-profiling-skill` covers in-kernel timelines for CuTe DSL kernels.

## Suggested approach

1. Read the problem files and estimate whether the task is memory-bound or compute-bound.
2. Check relevant examples for {gpu_arch} and consult KernelWiki if available.
3. Get a first implementation passing with `hiker selftest --quick`.
4. Profile the bottleneck and iterate.
5. For tasks with very different shapes, consider dispatching to different implementations by
   shape inside `run()` (bake autotune results into a table, and keep compilation out of the
   timed window).
6. `hiker submit` once you are confident.
"""


# Compute capability major version -> (architecture name, one-line hint for the agent).
_ARCH = {
    "9": ("Hopper", "Has WGMMA/TMA; no tcgen05/TMEM; cuTile is unavailable."),
    "10": ("Blackwell", "Has tcgen05/TMEM/TMA; Hopper's WGMMA is unavailable on this generation."),
}


def detect_gpu() -> Dict[str, str]:
    """Describe the local cards for the hardware line of SPEC, via the accelerator backend
    detected on this host (``accel.detect()``: NVIDIA, Ascend, Hygon, Moore Threads, MetaX).

    If the host query fails, report the hardware as unknown and suggest a local check.
    """
    backend = accel.detect()
    model = backend.describe()
    if model is None:
        return {"gpu_desc": f"unknown (host {backend.cli} query failed; check yourself with "
                            f"`hiker gpu-run {backend.cli}`)",
                "gpu_arch": "the actual hardware", "gpu_note": ""}
    gb = f", {model.mem_gb}GB" if model.mem_gb else ""
    note, head = "", model.arch
    if backend.name == "nvidia" and model.arch.startswith("SM"):
        cap = model.arch[2:]
        family, note = _ARCH.get(cap[:-1], ("", ""))
        head = f"{family}, {model.arch}" if family else model.arch
    return {"gpu_desc": f"{model.count}\u00d7 {model.name} ({head}{gb})",
            "gpu_arch": model.arch, "gpu_note": note}


class SolExecBenchProvider(TaskProvider):
    def __init__(self, repo: Optional[pathlib.Path] = None):
        self.repo = pathlib.Path(repo or util.bench_repo())

    # ---- task selection ----
    def list_tasks(self, selector: Dict[str, Any]) -> List[str]:
        """selector: {categories: {<cat>: {limit, include, exclude}}, operators: [name | {name}]}.

        A category is a custom-op category if ops/<cat>/ exists, else a SOL-ExecBench one.
        """
        out: List[str] = []
        for cat, cfg in (selector.get("categories") or {}).items():
            cfg = cfg or {}
            if cat in custom_op.categories():
                names = custom_op.list_ops(cat)
            else:
                d = self.repo / "data" / "benchmark" / cat
                names = sorted(p.name for p in d.iterdir()
                               if p.is_dir() and not p.name.startswith("__"))
            if cfg.get("include"):
                names = [n for n in names if n in set(cfg["include"])]
            if cfg.get("exclude"):
                names = [n for n in names if n not in set(cfg["exclude"])]
            limit = cfg.get("limit")
            if limit:
                names = names[: int(limit)]
            out.extend(f"{cat}/{n}" for n in names)
        for op in selector.get("operators") or []:
            name = op["name"] if isinstance(op, dict) else op
            if name not in out:
                out.append(name)
        return out

    # ---- materialization ----
    def problem_dir(self, task_id: str) -> pathlib.Path:
        """Source problem directory: a custom op under ops/ if one exists, else the benchmark.

        For a custom op this is the *source* directory (with baseline.py); materialize()
        stages the agent-visible part of it into the task dir.
        """
        custom = custom_op.find(task_id)
        if custom is not None:
            return custom
        cat, op = task_id.split("/", 1)
        # Resolve to the real path: bench_repo is a symlink, and the short-lived eval container
        # mounts only the symlink's **target**; the link itself doesn't exist there.
        return (self.repo / "data" / "benchmark" / cat / op).resolve()

    def materialize(self, task_id: str, dest: pathlib.Path, **kw) -> None:
        op = task_id.split("/", 1)[1]
        dest = pathlib.Path(dest)
        pdir = self.problem_dir(task_id)
        if not pdir.is_dir():
            raise FileNotFoundError(f"task not found: {pdir}")
        src = custom_op.find(task_id)

        for sub in ("task", "submit", "state", "ledger", "evals", "logs",
                    "queue/pending", "queue/running", "queue/done"):
            (dest / sub).mkdir(parents=True, exist_ok=True)

        if src is not None:
            # custom op: validate, then stage the agent-visible files into task/problem/
            # (inside the task dir, so the exec container's mount rules apply unchanged;
            # read-only for the agent, like the rest of task/)
            custom_op.check(src)
            pdir = custom_op.stage(src, dest / "task" / "problem").resolve()
            n_workloads = len(custom_op.load_workloads(pdir))
            metric = custom_op.metric(pdir)
        else:
            n_workloads = len(load_ref_rows(op))
            metric = custom_op.METRIC_SOL
        definition = json.loads((pdir / "definition.json").read_text())
        policy = kw.get("submit_policy") or {}
        manifest = {
            "task_id": task_id,
            "spec": "task/SPEC.md",
            "submit_dir": "submit",
            "entry": {"file": "kernel.py", "symbol": "run"},
            "objective": {
                "metric": "score_mean",
                "direction": "maximize",
                "par": 0.5 if metric == custom_op.METRIC_SOL else 1.0,
                "note": ("0.5 = on par with baseline_latency_ms; 1.0 = reaching SOL"
                         if metric == custom_op.METRIC_SOL else
                         "mean speedup over baseline_latency_ms; 1.0 = on par"),
            },
            "budget_seconds": int(kw.get("budget_seconds", 7200)),
            "submit_policy": {
                "max_submissions": int(policy.get("max_submissions", 50)),
                "min_interval_seconds": int(policy.get("min_interval_seconds", 120)),
            },
            "commands": {
                "selftest": ["hiker", "selftest"],
                "submit": ["hiker", "submit"],
                "status": ["hiker", "status"],
            },
            "bench": {
                "adapter": "sol_execbench",
                "problem_dir": str(pdir),
                "definition": definition["name"],
                "n_workloads": n_workloads,
                "kind": "custom" if src is not None else "sol_execbench",
                "metric": metric,
            },
        }
        baseline_kind = "csv"
        if src is not None:
            has_impl = (src / "baseline.py").is_file()
            baseline_kind = custom_op.baseline_kind(src)
            manifest["bench"].update({
                "op_source": str(src),
                "baseline_impl": custom_op.SRC_BASELINE if has_impl else custom_op.SRC_REFERENCE,
                "baseline_src": str(src / "baseline.py") if has_impl else "",
                "baseline_fingerprint": custom_op.baseline_fingerprint(src),
                "evaluator": "eval.py" if (src / "eval.py").is_file() else "sol-execbench",
            })
            # a changed op (workloads or baseline source) invalidates the frozen baseline
            old = util.read_json(dest / "task" / "manifest.json", {}) or {}
            if (old.get("bench") or {}).get("baseline_fingerprint") != \
                    manifest["bench"]["baseline_fingerprint"]:
                (dest / "task" / custom_op.MEASURED_CSV).unlink(missing_ok=True)
        util.write_json(dest / "task" / "manifest.json", manifest)

        desc = re.sub(r"\s+", " ", definition.get("description") or "").strip() or "(none)"
        (dest / "task" / "SPEC.md").write_text(
            SPEC_TEMPLATE.format(
                task_id=task_id,
                problem_dir=pdir,
                repo=self.repo,
                submit_dir=dest / "submit",
                task_dir=dest,
                n_workloads=n_workloads,
                description=desc,
                scoring=(SCORING_SOL if metric == custom_op.METRIC_SOL else SCORING_SPEEDUP)
                .format(baseline_note=BASELINE_NOTES.get(baseline_kind, "")),
                max_submissions=manifest["submit_policy"]["max_submissions"],
                min_interval_seconds=manifest["submit_policy"]["min_interval_seconds"],
                **detect_gpu(),
            )
        )

        # Only write the starting point into a brand-new submit/: it counts as new only when
        # neither kernel.py nor solution.json exists. Checking kernel.py alone is not enough --
        # when resuming / forking a workspace whose deliverable became kernel.cu (after lowering
        # to CUDA), it would get a reference-derived kernel.py written back and solution.json
        # overwritten back to pytorch.
        submit = dest / "submit"
        if not (submit / "kernel.py").exists() and not (submit / "solution.json").exists():
            kernel_seed.write_seed(pdir, submit, op)
