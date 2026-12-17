"""Bench adapter contract (DESIGN §4.5).

Switching benchmarks = writing a new adapter; flow / orchestrator / ledger stay untouched.
"""

from __future__ import annotations

import abc
import dataclasses
import pathlib
from typing import Any, Dict, List, Optional

# detail.csv columns (DESIGN §7.3)
DETAIL_HEADER = [
    "workload_index",
    "axes_json",
    "status",
    "latency_ms",
    "reference_latency_ms",
    "baseline_latency_ms",
    "sol_ms",
    "speedup_vs_reference",
    "speedup_vs_baseline",
    "speedup_vs_sol",
    "sol_score",
    # columns specific to A/B/A/B live pairing (eval.abab); empty for single-pass evals
    "baseline_source",   # csv (SOL-ExecBench pre-recorded) | recorded | baseline.py | reference
                         # (custom ops); abab's live A is never scored
    "ab_b1_ms", "ab_b2_ms",   # two timings of the candidate kernel (B)
    "ab_a1_ms", "ab_a2_ms",   # two timings of the baseline (A)
    "ab_spread_pct",     # max(A spread, B spread) as a relative percentage
    "ab_retests",        # number of retest rounds caused by jitter
]

SCHEMA_VERSION = 1


@dataclasses.dataclass
class EvalResult:
    status: str  # ok | partial_fail | error
    mode: str  # full | quick_head25 | quick_random
    n_passed: int
    n_total: int
    score_mean: float
    latency_geomean_ms: Optional[float]
    speedup_vs_sol_geomean: Optional[float]
    detail_csv: Optional[str] = None
    rows: List[Dict[str, Any]] = dataclasses.field(default_factory=list)
    eval_meta: Dict[str, Any] = dataclasses.field(default_factory=dict)
    error: Optional[str] = None
    #: What score_mean averages: "sol_score" (default) or "speedup" (custom ops without SOL).
    metric: str = "sol_score"
    speedup_vs_baseline_geomean: Optional[float] = None

    def to_json(self) -> Dict[str, Any]:
        return {
            "schema_version": SCHEMA_VERSION,
            "status": self.status,
            "mode": self.mode,
            "n_passed": self.n_passed,
            "n_total": self.n_total,
            "score_mean": self.score_mean,
            "latency_geomean_ms": self.latency_geomean_ms,
            "speedup_vs_sol_geomean": self.speedup_vs_sol_geomean,
            "speedup_vs_baseline_geomean": self.speedup_vs_baseline_geomean,
            "metric": self.metric,
            "detail_csv": self.detail_csv,
            "eval_meta": self.eval_meta,
            "error": self.error,
        }


class TaskProvider(abc.ABC):
    @abc.abstractmethod
    def list_tasks(self, selector: Dict[str, Any]) -> List[str]:
        ...

    @abc.abstractmethod
    def materialize(self, task_id: str, dest: pathlib.Path, **kw) -> None:
        ...


class Evaluator(abc.ABC):
    @abc.abstractmethod
    def evaluate(
        self,
        task_dir: pathlib.Path,
        *,
        mode: str = "full",
        subset: Optional[List[int]] = None,
        out_dir: Optional[pathlib.Path] = None,
    ) -> EvalResult:
        ...
