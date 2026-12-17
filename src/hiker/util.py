"""Shared helpers: atomic IO, file locks, CSV append, geometric mean, path resolution,
run directory naming.

The ledger single-writer rule (DESIGN §7) is enforced by `file_lock`: the lock lives on
the ledger file, not in the agent workspace, so it does not affect live_weave's semantics
of two uncoordinated agents (§4.3).
"""

from __future__ import annotations

import contextlib
import csv
import datetime
import errno
import fcntl
import json
import math
import os
import pathlib
import re
import tempfile
import time
from typing import Any, Dict, Iterable, List, Optional


def now_iso() -> str:
    return datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def now_ts() -> float:
    return datetime.datetime.now(datetime.timezone.utc).timestamp()


@contextlib.contextmanager
def file_lock(path: os.PathLike):
    """Cross-process exclusive lock. The lock file is <path>.lock; the protected file
    itself is never touched."""
    lock_path = pathlib.Path(str(path) + ".lock")
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(lock_path, os.O_CREAT | os.O_RDWR, 0o644)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX)
        yield
    finally:
        fcntl.flock(fd, fcntl.LOCK_UN)
        os.close(fd)


def write_json(path: os.PathLike, obj: Any) -> None:
    path = pathlib.Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=str(path.parent), suffix=".tmp")
    try:
        with os.fdopen(fd, "w") as f:
            json.dump(obj, f, indent=2, ensure_ascii=False)
        try:
            os.replace(tmp, path)
        except OSError as e:
            # On Lustre, if the target is the source of a single-file bind mount in
            # another mount ns (the run-level state.json is overlaid read-only into the
            # agent container, `container.RUN_READONLY`), renaming over it fails with
            # EBUSY (ext4 does not). Fall back to overwriting in place: this keeps the
            # inode, so the container's single-file bind still sees the new content.
            # Not atomic; read_json on the reader side returns default on partial JSON.
            if e.errno != errno.EBUSY:
                raise
            with open(tmp) as src, open(path, "r+") as dst:
                dst.write(src.read())
                dst.truncate()
            os.unlink(tmp)
    except BaseException:
        with contextlib.suppress(OSError):
            os.unlink(tmp)
        raise


def read_json(path: os.PathLike, default: Any = None) -> Any:
    try:
        with open(path) as f:
            return json.load(f)
    except (OSError, ValueError):
        return default


def append_csv(path: os.PathLike, header: List[str], row: Dict[str, Any]) -> None:
    """Append one row under the lock; write the header first if the file does not exist."""
    path = pathlib.Path(path)
    with file_lock(path):
        path.parent.mkdir(parents=True, exist_ok=True)
        new = not path.exists() or path.stat().st_size == 0
        with open(path, "a", newline="") as f:
            w = csv.DictWriter(f, fieldnames=header, extrasaction="ignore")
            if new:
                w.writeheader()
            w.writerow({k: ("" if row.get(k) is None else row.get(k)) for k in header})


def read_csv(path: os.PathLike) -> List[Dict[str, str]]:
    try:
        with open(path, newline="") as f:
            return list(csv.DictReader(f))
    except OSError:
        return []


def write_csv(path: os.PathLike, header: List[str], rows: Iterable[Dict[str, Any]]) -> None:
    path = pathlib.Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=header, extrasaction="ignore")
        w.writeheader()
        for r in rows:
            w.writerow({k: ("" if r.get(k) is None else r.get(k)) for k in header})


def geomean(xs: List[float]) -> Optional[float]:
    xs = [x for x in xs if x and x > 0]
    if not xs:
        return None
    return math.exp(sum(math.log(x) for x in xs) / len(xs))


def fmt(v: Optional[float], p: int = 6) -> str:
    return "" if v is None else f"{v:.{p}f}"


def human_secs(s: float) -> str:
    s = int(s)
    if s >= 3600:
        return f"{s // 3600}h{s % 3600 // 60}m"
    if s >= 60:
        return f"{s // 60}m"
    return f"{s}s"


# Run directory naming convention: yymmdd-hhmmss-{flow}[-{slug}]. The slug is an optional
# human-readable summary (e.g. lower-rewrite-011-rope), only for `ls runs/`; no code ever
# parses it out of the directory name.
# Nested flow names (ralph_loop_variants/cute-only) are written with - in the directory
# name (see run_id_flow).
RUN_SLUG_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,63}")


def run_id_flow(flow: str) -> str:
    """How a flow name is spelled in a run directory name: / becomes -, otherwise
    `hiker new` would create two directory levels.
    Top-level flow names (ralph_loop etc.) are kept as-is, so old names are unchanged."""
    return flow.replace("/", "-")


def check_run_slug(slug: str) -> str:
    """Validate the slug and return it unchanged; empty string = no suffix.
    Raises ValueError if invalid."""
    if slug and not RUN_SLUG_RE.fullmatch(slug):
        raise ValueError(f"invalid slug {slug!r}: only letters / digits / . _ - are allowed, "
                         f"the first character must be a letter or digit, max length 64")
    return slug


def make_run_id(flow: str, slug: str = "", ts: Optional[float] = None) -> str:
    """Build a run directory name per the convention; with an empty slug it matches the
    old yymmdd-hhmmss-{flow} format exactly."""
    rid = time.strftime("%y%m%d-%H%M%S", time.localtime(ts)) + f"-{run_id_flow(flow)}"
    return rid + (f"-{check_run_slug(slug)}" if slug else "")


def is_conventional_run_name(name: str, flow: str) -> bool:
    flow_re = re.escape(run_id_flow(flow))
    return re.fullmatch(rf"\d{{6}}-\d{{6}}-{flow_re}(?:-{RUN_SLUG_RE.pattern})?",
                        name) is not None


def repo_root() -> pathlib.Path:
    """Repository root. `HIKER_ROOT` wins (set inside the container); on the host it is
    derived from this file's location."""
    env = os.environ.get("HIKER_ROOT")
    if env:
        return pathlib.Path(env)
    return pathlib.Path(__file__).resolve().parents[2]


def bench_repo() -> pathlib.Path:
    """Path of the SOL-ExecBench repo (read-only)."""
    env = os.environ.get("HIKER_BENCH_REPO")
    if env:
        return pathlib.Path(env)
    return repo_root() / "bench_repo"


def workloads_csv() -> pathlib.Path:
    env = os.environ.get("HIKER_WORKLOADS_CSV")
    if env:
        return pathlib.Path(env)
    return repo_root() / "data" / "sol_execbench_workloads.csv"
