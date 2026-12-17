"""Host-side GPU broker daemon (DESIGN §4.6, decisions 13.1 / 13.2).

Agent containers **have no GPU devices and no docker.sock mounted**. Their only path to
compute is this unix socket: send "please run this command", the host queues it, picks a
GPU, runs a **short-lived exec container** that is destroyed afterwards, and sends the
result back.

## Security boundary (one item per §4.6 rule)

1. **Clients cannot choose the image**         -- they can only declare a purpose (eval or
   dev); the host picks the image for that purpose from runner.agent_image() / eval_image();
   an eval command declared as dev is upgraded back to eval by runner.classify(). Default eval.
2. **Clients cannot choose mounts**            -- mounts are computed by the fixed policy in
   runner._mount_roots: benchmark ro + the **task directory** containing cwd rw
   (runner.task_scope); extra_mounts outside the task directory are always rejected.
   Previously the whole --allow root (= all of runs/) was mounted rw into every exec
   container, and gpu-run could write into other runs.
3. **Clients cannot ask for privileged/caps**  -- the request has no such fields; extra fields
   are dropped. dev's root+SYS_ADMIN is granted **by the host per purpose**
   (runner._purpose_args), not requested by the client; eval gets no caps and no network.
4. **Clients cannot choose the GPU index**     -- the daemon picks one by policy within the
   --gpus range; only one GPU is visible inside the container.
5. **Clients cannot read/write out of bounds** -- cwd must be under one of the --allow roots.
6. **Clients cannot inject env vars**          -- env is filtered by the runner.ENV_ALLOW allowlist.

## Why mount the socket's **directory**, not the socket file

A single-file bind turns into a dead inode once the daemon restarts and recreates the socket;
connecting from inside the container then gives ENOENT with no way to self-heal. A directory
mount sees the recreated socket immediately -- the same pitfall hit earlier with a single-file
bind of settings.json.

    host:      /tmp/hiker-gpu/gpu.sock
    container: -v /tmp/hiker-gpu:/var/run/hiker   ->  HIKER_GPU_SOCKET=/var/run/hiker/gpu.sock

## Script submission only (decision 13.2)

Only "submit a command, wait for it to finish, get the result". **No** interactive long-lived
lease sessions -- there is no "borrow a GPU for half an hour and do whatever" mode, so a GPU
can never be held by one agent for long.
"""

from __future__ import annotations

import argparse
import contextlib
import json
import os
import pathlib
import socketserver
import threading
import time
from typing import Any, Dict, List, Optional, Set

from . import client as gpuc, policy as gpolicy, runner

_ALLOW_ROOTS: List[pathlib.Path] = []
_GPUS: Optional[Set[int]] = None   # GPU range (--gpus); None = all
_MAX_TIMEOUT = 7200
_log_lock = threading.Lock()
_log_path: pathlib.Path = pathlib.Path("/tmp/hiker-gpu/daemon.log")


def _log(msg: str) -> None:
    line = f"[gpud {time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime())}] {msg}"
    print(line, flush=True)
    with _log_lock, contextlib.suppress(OSError):
        _log_path.parent.mkdir(parents=True, exist_ok=True)
        with open(_log_path, "a") as f:
            f.write(line + "\n")


def _check_path(p: str, what: str) -> pathlib.Path:
    path = pathlib.Path(p).resolve()
    if not any(path == r or r in path.parents for r in _ALLOW_ROOTS):
        raise PermissionError(f"{what} is not under an allowed root: {path}")
    return path


def _check_mount(p: str, scope: pathlib.Path) -> Optional[pathlib.Path]:
    """Validate one extra_mount. None means "already mounted by the fixed policy, nothing to add".

    A caller declaring "I need to read/write this directory" is legitimate, but whether it
    gets it, and with what permissions, is the host's call. ``scope`` is the task directory
    containing cwd (runner.task_scope). Four outcomes:

      * under scope                    -> added as rw (where outputs land; already mounted
                                          with scope anyway)
      * under a fixed ro root          -> dropped. The benchmark is already mounted
                                          **read-only**; adding it again would make it
                                          writable, crossing the "the bench repo must never
                                          be modified" red line.
      * under --allow but outside scope -> rejected (another task / another run)
      * anything else                  -> rejected
    """
    path = pathlib.Path(p).resolve()
    if path == scope or scope in path.parents:
        return path
    for root, _ro in runner.fixed_roots():
        if path == root or root in path.parents:
            return None
    if any(path == r or r in path.parents for r in _ALLOW_ROOTS):
        raise PermissionError(f"extra_mount is not under this task's directory {scope}: {path}")
    raise PermissionError(f"extra_mount is not under an allowed root: {path}")


def handle(req: Dict[str, Any]) -> Dict[str, Any]:
    t_wait = time.time()
    cmd = [str(x) for x in (req.get("cmd") or [])]
    if not cmd:
        return {"rc": 2, "error": "empty command"}
    cwd = _check_path(req.get("cwd") or "", "cwd")
    stdout_path = req.get("stdout_path")
    if stdout_path:
        _check_path(str(pathlib.Path(stdout_path).parent), "stdout_path")
    timeout = min(int(req.get("timeout") or 1800), _MAX_TIMEOUT)
    policy = req.get("policy") or gpolicy.LEAST_OCCUPIED
    if policy not in gpolicy.POLICIES:
        return {"rc": 2, "error": f"unknown policy: {policy}"}
    requested = req.get("purpose") or runner.PURPOSE_EVAL
    if requested not in runner.PURPOSES:
        return {"rc": 2,
                "error": f"unknown purpose: {requested} (choices: {'/'.join(runner.PURPOSES)})"}
    purpose = runner.classify(cmd, requested)
    image = runner.image(purpose) if runner.backend() == "docker" else ""
    env = {k: str(v) for k, v in (req.get("env") or {}).items() if k in runner.ENV_ALLOW}
    # Clients may name directories to write to, but none may leave cwd's task directory
    scope = _check_path(str(runner.task_scope(cwd)), "task directory")
    extra = [m for m in (_check_mount(str(x), scope) for x in (req.get("extra_mounts") or []))
             if m]

    note = "" if purpose == requested else f"(declared {requested}, detected as an eval command)"
    _log(f"request policy={policy} timeout={timeout} purpose={purpose}{note} image={image} "
         f"cwd={cwd} cmd={cmd[0]} ...")
    with contextlib.ExitStack() as stack:
        # Same as client.gpu_run: TimeoutError is raised only when entering the with, so the
        # except must wrap enter_context. Also log a "done" line, so that the "request / done"
        # counts still match when checking that they have caught up before a restart.
        try:
            gpu = stack.enter_context(gpuc.lease(
                policy, wait_timeout=float(req.get("wait_timeout") or 3600.0), allow=_GPUS))
        except TimeoutError as e:
            waited = time.time() - t_wait
            _log(f"done gpu=- rc=124 (queued {waited:.0f}s) {e}")
            return {"rc": 124, "error": str(e), "waited_s": waited,
                    "purpose": purpose, "image": image}
        waited = time.time() - t_wait
        snap = gpolicy.snapshot(gpu)
        t0 = time.time()
        rc, timed_out, err = runner.execute(
            cmd, gpu=gpu, cwd=cwd, env=env, timeout=timeout,
            stdout_path=stdout_path, extra_mounts=extra,
            purpose=purpose,
        )
        dur = time.time() - t0
        _log(f"done gpu={gpu} rc={rc} {dur:.0f}s (queued {waited:.0f}s)")
        return {"rc": rc, "gpu": gpu, "duration_s": dur, "stdout_path": stdout_path,
                "timed_out": timed_out, "waited_s": waited, "gpu_snapshot": snap,
                "error": err, "purpose": purpose, "image": image}


class _Handler(socketserver.StreamRequestHandler):
    def handle(self) -> None:
        raw = self.rfile.read()
        try:
            req = json.loads(raw.decode() or "{}")
            resp = handle(req)
        except PermissionError as e:
            _log(f"rejected: {e}")
            resp = {"rc": 126, "error": str(e)}
        except Exception as e:
            _log(f"error: {e!r}")
            resp = {"rc": 125, "error": repr(e)}
        with contextlib.suppress(OSError):
            self.wfile.write(json.dumps(resp).encode())


class _Server(socketserver.ThreadingUnixStreamServer):
    daemon_threads = True
    allow_reuse_address = True


def serve(sock: pathlib.Path, allow: List[pathlib.Path], gpus: Optional[str] = None) -> None:
    global _ALLOW_ROOTS, _GPUS, _log_path
    _GPUS = gpolicy.parse_gpus(gpus)  # bad format fails at startup, not at the first GPU pick
    _ALLOW_ROOTS = [pathlib.Path(a).resolve() for a in allow]
    _log_path = sock.parent / "daemon.log"
    sock.parent.mkdir(parents=True, exist_ok=True)
    sock.unlink(missing_ok=True)
    srv = _Server(str(sock), _Handler)
    os.chmod(sock, 0o666)  # the uid inside containers may differ from the host
    _log(f"listening on {sock}  backend={runner.backend()}  "
         f"eval_image={runner.eval_image()}  agent_image={runner.agent_image()}")
    legacy = runner.legacy_env_warning()
    if legacy:
        _log(f"WARNING: {legacy}")
    _log(f"allowed roots: {[str(a) for a in _ALLOW_ROOTS]}")
    _log(f"GPU range: {gpolicy.describe(_GPUS)}")
    try:
        srv.serve_forever()
    finally:
        sock.unlink(missing_ok=True)


def main(argv=None) -> int:
    p = argparse.ArgumentParser(
        prog="hiker-gpud",
        description="Host-side GPU broker: queued compute access for GPU-less agent containers.",
    )
    p.add_argument("--socket", default="/tmp/hiker-gpu/gpu.sock")
    p.add_argument("--allow", action="append", default=[],
                   help="root allowed as cwd / write target; repeatable (at least the runs dir)")
    p.add_argument("--gpus", default=None,
                   help="only pick from these GPUs, comma-separated, e.g. 2,3,4,5; omitted = all. "
                        "Applies only to requests through this daemon (agent selftest / gpu-run); "
                        "the launcher's seed / official evaluation use gpu.gpus in run.yaml")
    a = p.parse_args(argv)
    if not a.allow:
        p.error("at least one --allow <runs dir> is required")
    if a.gpus is not None:
        try:
            gpolicy.parse_gpus(a.gpus)
        except ValueError as e:
            p.error(str(e))
    serve(pathlib.Path(a.socket), [pathlib.Path(x) for x in a.allow], gpus=a.gpus)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
