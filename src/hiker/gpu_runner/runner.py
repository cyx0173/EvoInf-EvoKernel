"""Where a GPU command actually gets executed (DESIGN §4.6).

Two backends with the same signature:
  * ``direct``  -- spawn a plain subprocess. Used when the host has sol-execbench installed.
  * ``docker``  -- a **short-lived exec container** (decision 13.1): one ``docker run --rm``
                   per GPU lease, destroyed when done. The default when the host has no
                   sol-execbench installed.

**Mounts and image are fixed host-side policy; callers cannot choose them** (§4.6 security
boundary). A request sent over the socket by an agent inside a container can only carry
cmd/cwd/env/timeout/policy/purpose; the daemon uses ``build_docker_cmd`` here to decide the
real docker arguments. ``purpose`` is just a choice between "eval" and "dev"; the image is
still picked by the host from two fixed values according to purpose (see ``image()``).

Paths use an **identity mapping**: host ``/data/...`` is the same path inside the
exec container, so absolute paths recorded in manifests and output paths in traces.jsonl are
valid on both sides without translation.
"""

from __future__ import annotations

import os
import pathlib
import shlex
import shutil
import subprocess
from typing import Dict, List, Optional, Sequence

from .. import util
from . import accel

# Env var keys allowed through into the exec container (allowlist; stops callers from
# injecting things like LD_PRELOAD)
ENV_ALLOW = tuple(dict.fromkeys((
    "CUDA_VISIBLE_DEVICES", "ASCEND_RT_VISIBLE_DEVICES", "HIP_VISIBLE_DEVICES",
    "MUSA_VISIBLE_DEVICES", "SOLEXECBENCH_CACHE_PATH", "FLASHINFER_TRACE_DIR",
    "HIKER_ROOT", "HIKER_BENCH_REPO", "HIKER_TASK_DIR", "HIKER_AGENT",
    "TORCH_CUDA_ARCH_LIST", "PYTHONPATH", "OMP_NUM_THREADS", "HF_HOME", "TRITON_CACHE_DIR",
    *accel.env_vars(),   # vendor-owned visible-device / runtime / collective variables
)))


def env_allow() -> tuple:
    """ENV_ALLOW plus any env vars from backends loaded dynamically (plugins)."""
    return tuple(dict.fromkeys(ENV_ALLOW + accel.env_vars()))


def backend() -> str:
    """``HIKER_EXEC=direct|docker``; if unset, auto-detect by whether the host has sol-execbench."""
    v = os.environ.get("HIKER_EXEC")
    if v:
        return v
    return "direct" if shutil.which("sol-execbench") else "docker"


#: Two images, two variants of the same infra/Dockerfile (the `WITH_IKET` switch).
#: The tag is the version string build.sh **measures from inside the built image** --
#: deliberately not `latest`: `hiker-agent:latest` was once silently replaced by an
#: external build with CuTe DSL 4.4.2 and without the Triton patch, after which every
#: Triton solution in selftest/submit died on startup with `launch.h not found`.
#:
#:   * agent image (CuTe DSL 4.6.3 + IKET): agent workspace container and ordinary
#:     `hiker gpu-run` commands. Profiling (run-iket) requires 4.6, so dev uses it.
#:   * eval image (CuTe DSL 4.4.2 = the official evaluation stack): selftest / submit / seed /
#:     `hiker eval`, plus gpu-run commands recognized as evals by `looks_like_eval()`.
#:     **Scoring only trusts this one.**
#:
#: Both carry the Triton patch and TileLang 0.1.11. Upgrade any package -> the version
#: string changes -> update it here.
DEFAULT_AGENT_IMAGE = accel.default_image("agent", "nvidia")
DEFAULT_EVAL_IMAGE = accel.default_image("eval", "nvidia")

#: The two purposes of gpu_run. **The default is eval**: if some host-side call site forgets
#: to pass it, better to land on the eval stack (profiling then fails loudly for lack of IKET)
#: than to let official evaluation silently run on 4.6.3.
PURPOSE_EVAL = "eval"
PURPOSE_DEV = "dev"
PURPOSES = (PURPOSE_EVAL, PURPOSE_DEV)

#: The exec image used to have a single variable, `HIKER_EXEC_IMAGE`. It is **no longer read**:
#: it was often set to `latest` in ~/.bashrc, and honoring it would silently point eval back
#: at that broken image.
LEGACY_IMAGE_ENV = "HIKER_EXEC_IMAGE"


def agent_image() -> str:
    """Image for the agent workspace container and gpu-run dev commands.

    Host-side `HIKER_AGENT_IMAGE` overrides it."""
    return os.environ.get("HIKER_AGENT_IMAGE") or accel.default_image("agent")


def eval_image() -> str:
    """Image for all evaluation (selftest / submit / seed / eval).

    Host-side `HIKER_EVAL_IMAGE` overrides it."""
    return os.environ.get("HIKER_EVAL_IMAGE") or accel.default_image("eval")


def image(purpose: str = PURPOSE_EVAL) -> str:
    """Host-side policy: clients **cannot** choose the image, only declare a purpose.

    Unknown purposes are treated as eval."""
    return agent_image() if purpose == PURPOSE_DEV else eval_image()


def legacy_env_warning() -> Optional[str]:
    """A hint when the host still sets the deprecated `HIKER_EXEC_IMAGE`.

    Printed at daemon / launcher startup."""
    v = os.environ.get(LEGACY_IMAGE_ENV)
    if not v:
        return None
    return (f"{LEGACY_IMAGE_ENV}={v} is deprecated and ignored; use HIKER_EVAL_IMAGE "
            f"for the eval image (currently {eval_image()}) and HIKER_AGENT_IMAGE "
            f"for the dev image (currently {agent_image()})")


# ---- Eval-command detection: gpu-run runs "any command"; an agent may hand-roll sol-execbench ----
_EVAL_BIN = "sol-execbench"
_EVAL_MODULE = "sol_execbench"
#: When a profiler wraps an eval command (`run-iket ... -- sol-execbench ...`) it stays dev:
#: profiling needs 4.6.3's IKET, and the eval image has no run-iket at all.
#: Kept for old references; the real check is per backend (``accel.profilers()``).
PROFILERS = accel.profilers("nvidia")


def _words(cmd: Sequence[str]) -> List[str]:
    """Flatten argv into words.

    Whole-string commands like `bash -c "a; b"` must be split too (abab looks like that)."""
    out: List[str] = []
    for arg in cmd:
        try:
            out += shlex.split(str(arg))
        except ValueError:  # unbalanced quotes etc.; fall back to whitespace split
            out += str(arg).split()
    return out


def looks_like_eval(cmd: Sequence[str]) -> bool:
    """Does the command invoke the official evaluator?

    I.e. a `sol-execbench` executable, or `-m sol_execbench...`.

    Only the executable name counts (basename exactly sol-execbench), not a substring -- the
    benchmark repo is mounted at `/sol-execbench` in the exec container, and an ordinary command
    like `python /sol-execbench/x.py` that reads a benchmark script must not be misclassified.
    This is a **soft** check; `python -c "import sol_execbench..."` and the like bypass it. It
    guards against misuse; the image on the scoring path is pinned host-side by purpose and does
    not rely on this.
    """
    words = _words(cmd)
    for i, w in enumerate(words):
        if os.path.basename(w.rstrip(";&|")) == _EVAL_BIN:
            return True
        if w == "-m" and i + 1 < len(words) and words[i + 1].split(".")[0] == _EVAL_MODULE:
            return True
    return False


def is_profiler(cmd: Sequence[str]) -> bool:
    return bool(cmd) and os.path.basename(str(cmd[0])) in accel.profilers()


def classify(cmd: Sequence[str], requested: str = PURPOSE_EVAL) -> str:
    """Effective purpose: declared eval stays eval; declared dev but the command is an eval
    (not wrapped by a profiler) -> eval.

    Only ever **upgrades** dev to eval, never the reverse -- host-side eval paths stay on the
    eval stack whatever the command looks like. Both the daemon and the host-local path go
    through this, so an eval command hand-rolled by an agent still lands on the eval image even
    if it bypasses `hiker gpu-run`'s detection and talks to the socket directly.
    """
    if requested != PURPOSE_DEV:
        return PURPOSE_EVAL
    if looks_like_eval(cmd) and not is_profiler(cmd):
        return PURPOSE_EVAL
    return PURPOSE_DEV


def bench_src() -> pathlib.Path:
    """The benchmark tree behind `/sol-execbench` and the identity-mapped ro root in exec
    containers -- **defined only here**.

    `fixed_roots()` and `build_docker_cmd()` used to each hardcode
    `$HIKER_WORKSPACE/SOL-ExecBench`; neither followed the move of the benchmark into a
    submodule, and as soon as someone changed only one of them, "the tree mounted into the
    container" and "the tree used to validate mounts" would diverge -- a divergence that shows
    up in detail.csv only as a single FAILED row. Hence one function.
    """
    return pathlib.Path(os.environ.get("HIKER_BENCH_SRC") or util.bench_repo()).resolve()


def fixed_roots() -> List[tuple]:
    """(host path, read-only?) -- fixed mounts **independent of the request**, hardcoded
    host-side. Now only the benchmark (ro).

    The daemon uses it too: if an extra_mount declared by a caller already falls under one of
    these roots, it is already mounted and need not (and must not) be rejected as a privilege
    escalation (the benchmark is ro; mounting it again would make it writable).

    The benchmark root **must be the same tree the rest of the repo agrees on**, so by default
    it follows `util.bench_repo()`'s fallback chain (`HIKER_BENCH_REPO` -> submodule
    `bench_repo/`). This used to hardcode `$HIKER_WORKSPACE/SOL-ExecBench` and missed the move
    of the benchmark into a submodule, so the `extra_mounts` declared by the evaluator
    (including the task's `bench_repo/data/benchmark/<category>`) were judged out of bounds by
    the daemon -> every `hiker selftest` got rc=126 (`extra_mount is not under an allowed root`)
    while seed/official scores were fine -- a very well-hidden symptom. `HIKER_BENCH_SRC` is
    kept as a host-side override (older deployments may use it).

    Two other shared rw roots were removed:
      * `STAGE_ROOT` (/tmp/hiker-stage) -- staged task files for evaluation had long been
        written into each eval's own out_dir; nobody wrote to this root anymore, and its only
        remaining effect was "all exec containers share one writable disk";
      * the compile-cache root (`SOLEXECBENCH_CACHE_PATH`) -- every run, eval and dev shared
        one rw directory, so something one agent put there could be read by another run's
        evaluation. The cache in exec containers is now private to the container
        (`CONTAINER_CACHE`, destroyed with it), which was already the de facto behavior:
        evaluation always passed the in-container path `/root/.cache/sol_execbench`, and the
        host copy was never used.
    """
    roots = []
    bench = bench_src()
    if _safe_is_dir(bench):
        roots.append((bench, True))
    # External accelerator plugin directories are read-only resources (mount identity-mapped
    # so hiker inside the container loads the same plugins as the host).
    for d in accel.plugin_dirs():
        p = pathlib.Path(d).resolve()
        if _safe_is_dir(p) and not any(_under(p, r) for r, _ in roots):
            roots.append((p, True))
    return roots


def _safe_is_dir(p: pathlib.Path) -> bool:
    """Optional directory probe; no permission (non-root reading /root/...) -> False."""
    try:
        return p.is_dir()
    except PermissionError:
        return False


#: Compile cache inside the exec container; no host directory is mounted, so it is destroyed
#: with the container (see `fixed_roots`).
CONTAINER_CACHE = "/root/.cache/sol_execbench"


def task_scope(cwd: os.PathLike) -> pathlib.Path:
    """What an exec container may write: the **task directory** containing cwd
    (the outermost ancestor with `task/manifest.json`).

    Outermost rather than nearest: the pre-submit snapshot of `hiker submit`,
    `tasks/<task>/evals/.presnap-*`, carries its own `task/manifest.json`, while its output is
    written to `tasks/<task>/evals/selftest-*`; using the nearest one would not mount that.
    When cwd is not under any task directory (a scratch dir for debugging), the scope is cwd itself.

    Previously the daemon mounted the whole `--allow` root (= all of runs/) rw into every exec
    container, and gpu-run could in practice write into other runs; the agent's own container
    mounts hid other runs, but the GPU-borrowing hop exposed them all again.
    """
    cwd = pathlib.Path(cwd).resolve()
    scope = cwd
    for p in [cwd, *cwd.parents]:
        if (p / "task" / "manifest.json").is_file():
            scope = p
    return scope


#: Subdirectories of the task directory that are read-only in the exec container. The task
#: directory is mounted rw as a whole (outputs go to evals/ and the workspace), but the ledger /
#: queue / task statement / outbox must not be modified by the evaluator or by the agent's
#: gpu-run commands -- and dev runs as root. Same policy as the agent container's
#: `container.TASK_READONLY`, plus outbox (only the hiker CLI in the agent container should
#: post to it; the exec container runs kernel code).
TASK_READONLY = ("ledger", "queue", "task", "outbox")


def readonly_overlays(cwd: os.PathLike) -> List[pathlib.Path]:
    """Subdirectories of this task directory to overlay read-only. Only existing ones: seed eval
    happens before the ledger is created; in a real run they are all pre-created when the
    agent container is built (`container.prepare_readonly`)."""
    scope = task_scope(cwd)
    if not (scope / "task" / "manifest.json").is_file():
        return []
    return [scope / x for x in TASK_READONLY if (scope / x).exists()]


def _under(p: pathlib.Path, root: pathlib.Path) -> bool:
    return p == root or root in p.parents


def _mount_roots(cwd: pathlib.Path, extra: Sequence[os.PathLike] = ()) -> List[tuple]:
    """(host path, read-only?). Fixed ro roots + task directory rw + extras outside both (rw).

    Whether an extra may leave the task directory is decided by the **caller**: the daemon
    rejects every socket-request extra outside the task directory (`daemon._check_mount`);
    host-side calls (broker / seed) are trusted and mounted as given.
    """
    roots = fixed_roots()
    for p in [task_scope(cwd), *(pathlib.Path(x) for x in extra)]:
        p = pathlib.Path(p).resolve()
        if not p.exists():
            continue
        if any(_under(p, r) for r, _ in roots):
            continue
        roots.append((p, False))
    return roots


#: Entrypoint of the dev container, replacing the image's /entrypoint.sh. Two jobs:
#:   1. **No clock locking.** The image entrypoint calls `lock_clocks()` before every command.
#:      When the container ran as a non-root uid the lock always failed, so it was harmless;
#:      with dev now root+SYS_ADMIN it would really lock the clocks of the leased **shared
#:      GPU** and reset them on exit -- wrecking the timing of other experiments on that GPU.
#:   2. **Hand root-owned outputs back to the host user at the end.** dev runs as root, so
#:      `__pycache__` / `iket_out` / `*.ncu-rep` written into the task directory would be
#:      root-owned, and neither the host-side broker nor the non-root agent in the container
#:      could delete or modify them. The command runs in a child process, TERM (timeouts go
#:      through `docker stop`) is forwarded to it, and after it has really exited we still
#:      chown, then exit with the command's own rc.
DEV_WRAPPER = r"""
"$@" &
pid=$!
trap 'kill -TERM "$pid" 2>/dev/null' TERM INT
wait "$pid"; rc=$?
while kill -0 "$pid" 2>/dev/null; do wait "$pid"; rc=$?; done
if [ -n "$HIKER_CHOWN" ]; then
  IFS=: read -r -a dirs <<< "$HIKER_CHOWN_PATHS"
  for d in "${dirs[@]}"; do
    find "$d" -xdev -uid 0 -exec chown -h "$HIKER_CHOWN" {} + 2>/dev/null
  done
fi
exit "$rc"
"""

#: Shared-memory size for the dev container's private IPC. dev is root+SYS_ADMIN; also granting
#: `--ipc=host` would let it read/write every host process's SysV/POSIX shared memory. eval is
#: not root and stays as before (matching the official run_docker).
DEV_SHM_SIZE = "16g"


def dev_cap_args() -> List[str]:
    """``--cap-add SYS_ADMIN`` for the dev container.

    The backend decides whether the host's docker daemon accepts capabilities
    (``AccelBackend.supports_cap_add``: Ascend's platform-hosted dockerd rejects any
    capability setting, so every dev ``hiker gpu-run`` would fail to start; dev is still
    root and timing/msprof work without it). ``HIKER_DEV_CAP_ADD=0`` forces it off.
    """
    if os.environ.get("HIKER_DEV_CAP_ADD", "1") == "0":
        return []
    return ["--cap-add", "SYS_ADMIN"] if accel.detect().supports_cap_add else []


def _purpose_args(purpose: str, rw_paths: Sequence[pathlib.Path]) -> List[str]:
    """Permission/network differences between the two purposes -- **only here**; clients
    cannot touch any of it.

      * eval: image default user (host uid), no extra caps, `--network none`. Least privilege
        on the scoring path; evaluation needs no network, and cutting it also blocks "pulling
        things from outside during evaluation".
      * dev : root + `SYS_ADMIN` + `--network none`. With the driver's `RmProfilingAdminOnly=1`,
        ncu needs root+SYS_ADMIN to read performance counters (a non-root uid gets
        ERR_NVGPUCTRPERM; granting the cap to non-root does nothing, CapEff stays 0). No
        distinction on whether ncu/nsys wraps the command -- a deliberate decision: every
        non-eval command gets it. Companions: private IPC (see DEV_SHM_SIZE), an entrypoint
        that skips clock locking, and a final chown (see DEV_WRAPPER).
        No network (deliberate decision): ncu / nsys / run-iket / Triton JIT need no network,
        and the container is destroyed after the run so installed packages don't persist --
        downloads belong in the networked agent workspace container; the most privileged of
        the three containers should not get an extra way out.
    """
    if purpose != PURPOSE_DEV:
        return ["--ipc=host", "--network", "none"]
    args = ["--user", "0:0", *dev_cap_args(), "--shm-size", DEV_SHM_SIZE,
            "--network", "none", "--entrypoint", "/bin/bash"]
    uid, gid = os.getuid(), os.getgid()
    if uid != 0:
        args += ["-e", f"HIKER_CHOWN={uid}:{gid}",
                 "-e", "HIKER_CHOWN_PATHS=" + ":".join(str(p) for p in rw_paths)]
    return args


def build_docker_cmd(
    cmd: Sequence[str], *, gpu: int, cwd: os.PathLike,
    env: Dict[str, str], extra_mounts: Sequence[os.PathLike] = (),
    purpose: str = PURPOSE_EVAL,
) -> List[str]:
    """Full arguments for `docker create` (excluding `create` itself)."""
    cwd = pathlib.Path(cwd).resolve()
    bench = bench_src()
    roots = _mount_roots(cwd, extra_mounts)
    args = [
        *accel.detect().docker_device_args(gpu),
        "--ulimit", "memlock=-1", "--ulimit", "stack=67108864",
        "-w", str(cwd),
    ]
    if bench.exists():
        # The image entrypoint insists that /sol-execbench is a mount point with the trace dir
        # under it, so the repo is mounted twice: once for the entrypoint, once identity-mapped
        # for absolute paths. Deployments without a bench_repo (e.g. pure operator packs) skip it.
        args += [
            "-v", f"{bench}:/sol-execbench:ro",
            "-e", "FLASHINFER_TRACE_DIR=/sol-execbench/data/flashinfer-trace",
        ]
    args += _purpose_args(purpose, [p for p, ro in roots if not ro])
    for path, ro in roots:
        args += ["-v", f"{path}:{path}" + (":ro" if ro else "")]
    for path in readonly_overlays(cwd):
        args += ["--mount", f"type=bind,source={path},target={path},readonly"]
    # Only one card is visible in the exec container; the variable name/value come from
    # the backend (NVIDIA renumbers to 0; Ascend takes the host chip number).
    allowed = env_allow()
    safe_env = {k: v for k, v in env.items() if k in allowed}
    for k in accel.visible_env_vars():
        safe_env.pop(k, None)
    safe_env.update(accel.visible_env(gpu))
    backend = accel.detect()
    if not backend.is_default:
        safe_env.setdefault("HIKER_ACCEL", backend.name)
    pdirs = accel.plugin_dirs()
    if pdirs:
        safe_env["HIKER_ACCEL_PLUGIN_DIR"] = os.pathsep.join(
            str(pathlib.Path(d).resolve()) for d in pdirs)
    safe_env.setdefault("SOLEXECBENCH_CACHE_PATH", CONTAINER_CACHE)
    # Inductor's parallel compile subprocesses in an exec container can report
    # "Could not find an active GPU backend"; any torch.compile-generated Triton kernel
    # then scores RUNTIME_ERROR in official evaluation. Fixed host-side.
    safe_env["TORCHINDUCTOR_COMPILE_THREADS"] = "1"
    for k, v in safe_env.items():
        args += ["-e", f"{k}={v}"]
    if purpose == PURPOSE_DEV:
        return [*args, image(purpose), "-c", DEV_WRAPPER, "hiker-dev", *cmd]
    return [*args, image(purpose), *cmd]


# `_docker()` folds "the docker CLI itself is stuck / cannot start" into this returncode. It is
# a value docker never returns, so it cannot collide with container exit codes (0-255) or
# docker's own 125/126/127.
_DOCKER_STUCK = -9000
#: Grace period in seconds for `docker stop` after a timeout (TERM -> wait -> KILL).
STOP_GRACE_S = 20


def _docker(args: List[str], timeout: int = 60) -> subprocess.CompletedProcess:
    """Run one docker CLI command and **never raise**.

    Incident: under heavy machine load (many concurrent runs + a nearly full root partition)
    ``docker start`` hung for the full 60s and raised ``TimeoutExpired``; then the
    ``docker rm -f`` in ``_run_docker``'s ``finally`` **also** timed out and raised a second
    exception that masked the first. The whole chain bubbled up to ``broker._handle`` and the
    ticket was marked ``status=error`` -- the official score for that agent submission was
    lost (the ticket was charged against the quota but got no score).

    Slow docker is **not** an evaluation failure, and the cleanup path must never swallow the
    original error. So timeouts / OSError are folded into a CompletedProcess with
    returncode != 0, and callers handle it via the existing ``(rc, timed_out, error)`` convention.
    """
    try:
        return subprocess.run(["docker", *args], capture_output=True, text=True, timeout=timeout)
    except subprocess.TimeoutExpired:
        msg = f"docker {args[0]} timed out after {timeout}s"
    except OSError as e:  # docker CLI missing / fork failed
        msg = f"docker {args[0]} could not be executed: {e}"
    return subprocess.CompletedProcess(args, _DOCKER_STUCK, "", msg)


def _run_docker(
    cmd: Sequence[str], *, gpu: int, cwd: os.PathLike, env: Dict[str, str],
    timeout: int, stdout_path: Optional[os.PathLike], extra_mounts: Sequence[os.PathLike],
    purpose: str = PURPOSE_EVAL,
) -> tuple:
    """create -> start -> wait -> logs -> rm.

    **`docker run` cannot be used**: on this setup the docker CLI swallows the container's
    whole stdout/stderr when not on a tty (and the rc gets distorted too), so logs can only be
    fetched afterwards with `docker logs`. Same pitfall as `docker exec` returning rc=0 with no
    output at all.
    """
    args = build_docker_cmd(cmd, gpu=gpu, cwd=cwd, env=env, extra_mounts=extra_mounts,
                            purpose=purpose)
    cre = _docker(["create", *args])
    if cre.returncode != 0:
        return 127, False, f"docker create failed: {cre.stderr.strip()[:500]}"
    cid = cre.stdout.strip()

    def dump(note: str = "") -> None:
        if not stdout_path:
            return
        logs = _docker(["logs", cid], timeout=120)
        pathlib.Path(stdout_path).parent.mkdir(parents=True, exist_ok=True)
        with open(stdout_path, "a") as f:
            f.write(f"# container={cid[:12]} {note}\n")
            f.write(logs.stdout)
            f.write(logs.stderr)

    try:
        st = _docker(["start", cid])
        if st.returncode != 0:
            dump("start failed")
            stuck = st.returncode == _DOCKER_STUCK
            # docker stuck != command timeout: rc is 127 (could not start), timed_out stays
            # False, so the broker sees "this didn't run" rather than "the candidate timed out".
            how = "stuck" if stuck else "failed"
            return 127, False, f"docker start {how}: {st.stderr.strip()[:500]}"
        w = _docker(["wait", cid], timeout=timeout)
        if w.returncode == _DOCKER_STUCK:
            # `docker wait` hitting the timeout = the container itself did not finish in time.
            # That is a **command timeout**, same semantics as the old `TimeoutExpired` branch
            # (rc=124 + timed_out=True). stop rather than kill: TERM first so the entrypoint
            # can clean up (eval unlocks clocks / dev chowns root-owned outputs back to the host
            # user), then KILL once the grace period expires.
            _docker(["stop", "-t", str(STOP_GRACE_S), cid], timeout=STOP_GRACE_S + 60)
            dump("killed: timeout")
            return 124, True, f"timed out after {timeout}s"
        rc = int((w.stdout or "1").strip() or 1)
        dump()
        return rc, False, None
    finally:
        _docker(["rm", "-f", cid])  # never raises -- see the `_docker` docstring


def execute(
    cmd: Sequence[str], *, gpu: int, cwd: os.PathLike, env: Dict[str, str],
    timeout: int, stdout_path: Optional[os.PathLike] = None,
    extra_mounts: Sequence[os.PathLike] = (),
    purpose: str = PURPOSE_EVAL,
) -> tuple:
    """Return (rc, timed_out, error). stdout/stderr are merged into stdout_path.

    ``purpose`` only affects which image the docker backend uses; the direct backend has no
    image to choose.
    """
    mode = backend()
    if stdout_path:
        pathlib.Path(stdout_path).parent.mkdir(parents=True, exist_ok=True)
        img = f" purpose={purpose} image={image(purpose)}" if mode == "docker" else ""
        with open(stdout_path, "w") as f:
            f.write(f"# backend={mode} gpu={gpu}{img}\n# $ {' '.join(cmd)}\n\n")

    if mode == "docker":
        return _run_docker(cmd, gpu=gpu, cwd=cwd, env=env, timeout=timeout,
                           stdout_path=stdout_path, extra_mounts=extra_mounts,
                           purpose=purpose)

    run_env = dict(os.environ)
    allowed = env_allow()
    run_env.update({k: v for k, v in env.items() if k in allowed})
    run_env.update(accel.detect().host_env(gpu))
    out_f = None
    try:
        if stdout_path:
            # No `with`: the handle must outlive subprocess.run; it is closed in the finally below
            out_f = open(stdout_path, "a")  # noqa: SIM115
        proc = subprocess.run(
            list(cmd), cwd=str(cwd), env=run_env,
            stdout=out_f or subprocess.DEVNULL,
            stderr=subprocess.STDOUT if out_f else subprocess.DEVNULL,
            stdin=subprocess.DEVNULL, timeout=timeout,
        )
        return proc.returncode, False, None
    except subprocess.TimeoutExpired:
        return 124, True, f"timed out after {timeout}s"
    except OSError as e:
        return 127, False, str(e)
    finally:
        if out_f:
            out_f.close()
