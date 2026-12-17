"""gpu_run() -- borrow a GPU and run one command on it (DESIGN §4.6).

Two paths with the same signature; callers need not know which side they are on:

  * **Host side** (orchestrator / broker): take a file-lock lease locally, then hand off
    to runner.py for execution (short-lived exec container, decision 13.1).
  * **Container side** (the agent's `hiker selftest`): the agent container **has no GPU
    devices mounted**; it can only write the request to the unix socket pointed to by
    `HIKER_GPU_SOCKET`, and the host daemon queues it, picks a GPU and starts the container.
    A request can only carry cmd/cwd/env/timeout/policy -- image, mounts, privileged and
    GPU index are all decided by the host (§4.6 security boundary).

Lease semantics: a GPU is lent to only one hiker job at a time (our own jobs never stack),
but LEAST_OCCUPIED allows sharing with **external** processes. The lease is released
automatically when the fd is closed, so crashes/timeouts never leave a "GPU held forever" ghost.
"""

from __future__ import annotations

import contextlib
import dataclasses
import fcntl
import json
import os
import pathlib
import socket
import time
from typing import Dict, Optional, Sequence, Set

from . import policy as gpolicy, runner


def lease_dir() -> pathlib.Path:
    p = pathlib.Path(os.environ.get("HIKER_GPU_LEASE_DIR", "/tmp/hiker-gpu-leases"))
    p.mkdir(parents=True, exist_ok=True)
    return p


def socket_path() -> Optional[pathlib.Path]:
    p = os.environ.get("HIKER_GPU_SOCKET")
    if not p:
        return None
    sp = pathlib.Path(p)
    return sp if sp.exists() else None


@dataclasses.dataclass
class GpuRunResult:
    rc: int
    gpu: Optional[int]
    duration_s: float
    stdout_path: Optional[str] = None
    timed_out: bool = False
    waited_s: float = 0.0
    gpu_snapshot: Dict[str, object] = dataclasses.field(default_factory=dict)
    error: Optional[str] = None
    purpose: str = runner.PURPOSE_EVAL   # effective purpose (classify may upgrade it to eval)
    image: str = ""                      # image actually used; empty for the direct backend


@contextlib.contextmanager
def lease(policy: str = gpolicy.LEAST_OCCUPIED, *, wait_timeout: float = 3600.0, poll: float = 5.0,
          allow: Optional[Set[int]] = None):
    """Block until a GPU lease is acquired; yield the GPU index.

    ``allow`` = GPU range (None = all)."""
    forced = os.environ.get("HIKER_GPU")
    if forced and allow is not None and int(forced) not in allow:
        raise ValueError(f"HIKER_GPU={forced} is outside the GPU range {gpolicy.describe(allow)}")
    t0 = time.time()
    while True:
        cands = [int(forced)] if forced else [
            g.index for g in gpolicy.candidates(policy, allow=allow)]
        for idx in cands:
            path = lease_dir() / f"gpu{idx}.lease"
            fd = os.open(path, os.O_CREAT | os.O_RDWR, 0o644)
            try:
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except OSError:
                os.close(fd)
                continue
            try:
                os.ftruncate(fd, 0)
                os.write(fd, f"pid={os.getpid()} since={time.time():.0f}\n".encode())
                yield idx
            finally:
                with contextlib.suppress(OSError):
                    fcntl.flock(fd, fcntl.LOCK_UN)
                    os.close(fd)
            return
        if time.time() - t0 > wait_timeout:
            raise TimeoutError(
                f"timed out waiting for a GPU lease (policy={policy}, "
                f"waited {time.time() - t0:.0f}s)."
                + ("" if policy != gpolicy.NOT_OCCUPIED
                   else " NOT_OCCUPIED requires a fully idle GPU; GPUs here are often"
                        " used by external processes.")
            )
        time.sleep(poll)


def _remote_run(sock: pathlib.Path, req: Dict) -> GpuRunResult:
    """Hand the request to the host daemon; it queues, picks a GPU, runs a short-lived container."""
    t0 = time.time()
    try:
        s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        s.settimeout(float(req.get("timeout", 1800)) + 3600.0)  # plus queueing time
        s.connect(str(sock))
        s.sendall((json.dumps(req) + "\n").encode())
        s.shutdown(socket.SHUT_WR)
        buf = b""
        while chunk := s.recv(65536):
            buf += chunk
        s.close()
    except (OSError, socket.timeout) as e:
        return GpuRunResult(rc=125, gpu=None, duration_s=time.time() - t0,
                            error=f"gpu daemon unreachable ({sock}): {e}")
    try:
        r = json.loads(buf.decode() or "{}")
    except json.JSONDecodeError:
        return GpuRunResult(rc=125, gpu=None, duration_s=time.time() - t0,
                            error=f"gpu daemon returned an invalid response: {buf[:200]!r}")
    return GpuRunResult(
        rc=int(r.get("rc", 125)), gpu=r.get("gpu"),
        duration_s=float(r.get("duration_s", 0.0)),
        stdout_path=r.get("stdout_path"), timed_out=bool(r.get("timed_out")),
        waited_s=float(r.get("waited_s", 0.0)), gpu_snapshot=r.get("gpu_snapshot") or {},
        error=r.get("error"), purpose=r.get("purpose") or req.get("purpose", ""),
        image=r.get("image") or "",
    )


def gpu_run(
    cmd: Sequence[str],
    *,
    cwd: os.PathLike,
    timeout: int = 1800,
    policy: str = gpolicy.LEAST_OCCUPIED,
    gpus: int = 1,
    env: Optional[Dict[str, str]] = None,
    stdout_path: Optional[os.PathLike] = None,
    wait_timeout: float = 3600.0,
    extra_mounts: Sequence[os.PathLike] = (),
    purpose: str = runner.PURPOSE_EVAL,
    allow_gpus: Optional[Set[int]] = None,
) -> GpuRunResult:
    """Borrow one GPU and run cmd. stdout/stderr are merged into stdout_path.

    ``purpose`` selects the image's **purpose** (not the image itself): the default eval =
    the official evaluation stack; only `hiker gpu-run`'s dev/profiling commands pass dev.
    Eval commands under dev are upgraded back to eval by runner.classify() -- the daemon does
    this on the socket path and this function does it on the host-local path, same rule.

    ``extra_mounts`` are directories that **must be writable** (where outputs land). By
    default the exec container only mounts cwd; cross-directory writes (e.g. the eval
    snapshot in A, outputs written to B) must be declared here, otherwise the path is a
    nonexistent read-only path inside the container. The daemon still validates them
    against --allow, so an agent inside a container cannot escape.

    ``allow_gpus`` only applies to the host-local path (the launcher's seed / broker pass it
    in from run.yaml `gpu.gpus`); the socket path **does not send** it -- the GPU range is set
    by gpud's `--gpus`, and the protocol deliberately does not let clients pick GPUs.
    """
    if gpus != 1:
        raise NotImplementedError("only gpus=1 is supported")

    sock = socket_path()
    if sock:
        return _remote_run(sock, {
            "cmd": list(cmd), "cwd": str(pathlib.Path(cwd).resolve()),
            "env": dict(env or {}), "timeout": int(timeout), "policy": policy,
            "stdout_path": str(stdout_path) if stdout_path else None,
            "wait_timeout": float(wait_timeout),
            "extra_mounts": [str(m) for m in extra_mounts],
            "purpose": purpose,
        })

    purpose = runner.classify(cmd, purpose if purpose in runner.PURPOSES else runner.PURPOSE_EVAL)
    image = runner.image(purpose) if runner.backend() == "docker" else ""

    t_wait = time.time()
    with contextlib.ExitStack() as stack:
        # lease() is a contextmanager: the no-GPU TimeoutError is raised only **when entering
        # the with**, so it can only be caught by wrapping enter_context in try (this used to
        # be dead code).
        try:
            gpu = stack.enter_context(lease(policy, wait_timeout=wait_timeout, allow=allow_gpus))
        except TimeoutError as e:
            return GpuRunResult(rc=124, gpu=None, duration_s=0.0,
                                waited_s=time.time() - t_wait, error=str(e),
                                purpose=purpose, image=image)
        waited = time.time() - t_wait
        snap = gpolicy.snapshot(gpu)
        t0 = time.time()
        rc, timed_out, err = runner.execute(
            cmd, gpu=gpu, cwd=cwd, env=dict(env or {}), timeout=timeout,
            stdout_path=stdout_path, extra_mounts=extra_mounts, purpose=purpose,
        )
        return GpuRunResult(
            rc=rc, gpu=gpu, duration_s=time.time() - t0,
            stdout_path=str(stdout_path) if stdout_path else None,
            timed_out=timed_out, waited_s=waited, gpu_snapshot=snap, error=err,
            purpose=purpose, image=image,
        )
