"""GPU selection policy (DESIGN §4.6).

LEAST_OCCUPIED -- sort by memory.free descending; sharing a GPU with external processes is allowed.
NOT_OCCUPIED   -- require a GPU nobody is using; otherwise queue and wait, never fall back to
                  sharing.

Cards are listed by the accelerator backend detected on this host (`accel.detect()`:
NVIDIA, Huawei Ascend, Hygon DCU, Moore Threads, MetaX). Note: process listings (e.g.
`nvidia-smi --query-compute-apps`) may return nothing under container/namespace isolation
even when memory is in use. So NOT_OCCUPIED requires "no compute app **and** used memory
below free_threshold_mb", belt and braces. This is also why §13.5 says the policy is
currently hard to validate.

**GPU range**: `candidates(allow={2,3,4,5})` restricts both policies to those GPUs;
None = all. **Explicit argument only, no environment variable**: gpud's range comes from
`hiker-gpud --gpus`, the launcher's (seed / broker official evaluation) from run.yaml's
`gpu.gpus`, both parsed by `parse_gpus()`. Use it to keep GPUs out when they are shared with
other experiments or have a faulty driver (e.g. one on which ncu hangs). The client protocol
has no such field, so agents cannot change it.
"""

from __future__ import annotations

from typing import Dict, Iterable, List, Optional, Set, Union

from . import accel

LEAST_OCCUPIED = "LEAST_OCCUPIED"
NOT_OCCUPIED = "NOT_OCCUPIED"
POLICIES = (LEAST_OCCUPIED, NOT_OCCUPIED)
GpuSpec = Union[None, int, str, Iterable[int]]


def parse_gpus(spec: GpuSpec) -> Optional[Set[int]]:
    """GPU range: `"2,3,4,5"` / `[2,3,4,5]` / `2` -> {...}; None / empty -> None (= unrestricted).

    Malformed input raises ValueError instead of being silently loosened (`2-5` is rejected too).
    """
    if spec is None or (isinstance(spec, str) and not spec.strip()):
        return None
    try:
        if isinstance(spec, bool):
            raise ValueError
        if isinstance(spec, int):
            out = {spec}
        elif isinstance(spec, str):
            out = {int(x) for x in spec.replace(" ", "").split(",") if x != ""}
        else:
            items = list(spec)
            if any(isinstance(x, bool) or not isinstance(x, int) for x in items):
                raise ValueError
            out = set(items)
    except (TypeError, ValueError):
        raise ValueError("GPU range must be a list of GPU indices, e.g. 2,3,4,5 or [2,3,4,5]; "
                         f"got {spec!r}") from None
    if not out or min(out) < 0:
        raise ValueError(f"GPU range needs at least one non-negative GPU index; got {spec!r}")
    return out


def describe(allow: Optional[Set[int]]) -> str:
    return "all" if allow is None else ",".join(map(str, sorted(allow)))


#: Card record used by the policies; defined by the accelerator layer (``accel.CardInfo``).
GpuInfo = accel.CardInfo


def query() -> List[GpuInfo]:
    """All cards on this host, from the detected accelerator backend (``accel.detect()``)."""
    return accel.detect().query()


def candidates(policy: str, *, exclude: Optional[Set[int]] = None,
               allow: Optional[Set[int]] = None) -> List[GpuInfo]:
    """Candidate GPUs for the policy, sorted by preference (best first).

    ``allow`` = GPU range, None = all."""
    exclude = exclude or set()
    gpus = [g for g in query()
            if g.index not in exclude and (allow is None or g.index in allow)]
    if policy == NOT_OCCUPIED:
        gpus = [g for g in gpus if not g.occupied]
    elif policy != LEAST_OCCUPIED:
        raise ValueError(f"unknown policy: {policy!r} (expected one of {POLICIES})")
    gpus.sort(key=lambda g: (-g.mem_free_mb, g.util_pct, g.index))
    return gpus


def snapshot(index: int) -> Dict[str, object]:
    for g in query():
        if g.index == index:
            return {
                "gpu": g.index,
                "mem_free_mb": g.mem_free_mb,
                "mem_used_mb": g.mem_used_mb,
                "other_procs": g.n_procs,
            }
    return {"gpu": index}
