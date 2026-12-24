"""One agent container per run: created when the run starts, destroyed when it ends (DESIGN §4.6).

Why we moved from "one long-lived hiker-agent container" to "one container per run":

  * **Isolation**: each container mounts only its own run directory writable, and masks
    `$LAB/runs` with an empty directory before mounting this run's directory back on top.
    The agent can neither see nor write other runs, so runs cannot contaminate or peek at
    each other.
  * **Artifacts survive**: the agent CLIs' session directories in the container
    (/root/.claude, /root/.codex, /root/.gemini) are mounted straight from
    `runs/<id>/.agent-home/`. After
    the container is destroyed these artifacts are still in the run directory, so post-hoc
    analysis (step_curve etc.) reads them directly, no docker cp needed.
  * **Reaping**: when the launcher exits (or crashes), `docker rm -f` takes every agent
    process in the container with it. Previously, a dead launcher left claude running in
    the container, still burning tokens (orphan processes).
  * **Credential isolation**: the container's `/root/.claude` is private to this run;
    settings.json is copied from the in-repo skeleton `infra/claude-settings.json`
    (**contains no key / base_url**), and the host's `~/.claude` is never mounted - see below.

The security boundary is identical to the old infra/container.sh and may only ever shrink:
  **no GPU** (no --gpus), **no docker.sock**; compute is only available by asking the host's
  hiker-gpud via /var/run/hiker/gpu.sock. Do not open either of these holes for convenience.

**Why the host `~/.claude` is not mounted**: we used to mount the host's `/root/.claude`
read-only as `/host-claude` and symlink its settings.json into the container. Two consequences:

  1. **run.yaml's base_url / api_key_env were silently overridden**. Measured: with the
     process env's `ANTHROPIC_BASE_URL` pointed at an unreachable 127.0.0.1:9 and an invalid
     key, claude still answered normally - it used the host key and host base_url from the
     `env` section of settings.json, overriding everything the driver injected for this run
     via `docker exec -e`. So "different runs use different providers" comparisons could not
     be configured at all, and nothing in the logs showed it.
  2. **Far more exposure than needed**: the whole `~/.claude` was mounted - projects/ (full
     transcripts of every host session), history.jsonl, shell-snapshots/, plans/. The agent
     needs none of it, yet could read all of it.

Now: `<run>/.agent-home/claude/` is mounted as the container's `/root/.claude`, and its
settings.json is copied from the in-repo skeleton at create time (the skeleton has **no
env.ANTHROPIC_***, so key/url fall back to the process environment injected by the driver =
run.yaml + secrets.env decide). An existing copy is not overwritten: to tune settings for a
single run, edit that file directly.

**Read-only ledger**: the run directory as a whole is writable, but the run-level `ledger/`
and `state.json`, plus each task's `ledger/`, `queue/` and `task/` (spec + manifest), get an
extra read-only mount on top (`protected_paths`). Previously an agent could bypass the quota
just by dropping a json into `queue/pending/`, and could also edit `submissions.csv` or the
`submit_policy` in the manifest. In-container `hiker selftest` / `submit` therefore go
through the outbox `tasks/<task>/outbox/`, and the host broker records and enqueues on their
behalf (`submit/outbox.py`). Read-only mount sources must exist at `docker run` time, so the
launcher runs `prepare_task` before creating the container, and `create()` calls
`prepare_readonly` again as a fallback. We use `--mount` rather than `-v`: when the source is
missing, `-v` silently creates an empty directory on the host while `--mount` errors out
(fail-closed).
**Task directories added mid-run are not protected** - in this repo all tasks of a run are
fixed before it starts, so this does not happen.

**Shared auto-memory (run.yaml `memory_sharing: on|off`, default off)**:
when on, the repo-root shared-memory directory `shared-memory/` (accumulated shared memory)
is mounted **writable** at `SHARED_MEMORY_TARGET` in the container, and this run's
settings.json gets `autoMemoryDirectory` pointing there - every claude session in the
container (whatever task its cwd is) reads and writes the same memory, and what it writes
lands directly in the host's shared-memory directory, where a human reviews and commits it.
claude's default auto-memory is per-cwd (`~/.claude/projects/<cwd>/memory/`), so when off
each task keeps its own memory, confined to this run, as before. codex is unaffected (its
memory mechanism differs; not wired up yet). When off we additionally mask `shared-memory/`
and its git objects inside the read-only repo-root mount with empty directories, otherwise
the agent could still browse them - "no shared memory" has to mean exactly that for the
comparison to be clean.

Container name = `hiker-run-<first 12 hex chars of sha1 of the run dir path>`: deterministic
and traceable; re-running the same run reuses the same name (leftovers are `docker rm -f`'d
first).
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import os
import pathlib
import subprocess
from typing import Dict, List, Optional

from ..gpu_runner import accel as _accel, runner as _runner
from ..submit import outbox as _outbox, queue as _queue

#: Agent workspace container = agent image (CuTe DSL 4.6.3 + IKET), the same one used for
#: `hiker gpu-run` dev commands; evaluation uses another (runner.DEFAULT_EVAL_IMAGE). The
#: versioned tag is written in exactly one place, in runner.
DEFAULT_IMAGE = _runner.DEFAULT_AGENT_IMAGE

# In-container runtime patch: only creates directories. settings.json is no longer a symlink
# to the host copy - create() copies it from the in-repo skeleton into
# <run>/.agent-home/claude/, which *is* the container's /root/.claude.
# Everything else (onboarding marker /root/.claude.json, hiker shim, dependencies) is baked
# into the image.
_SETUP = (
    "mkdir -p /root/.claude/skills /root/.claude/projects "
    "/root/.codex /root/.codex/skills "
    "/root/.gemini/antigravity-cli/skills; "
    # Some vendor images ship no `hiker` command (the 910C agent image only bakes a
    # `solx` shim); the container runs hiker from source (PYTHONPATH=lab/src), so
    # provide the CLI entry point here when it is missing.
    "if ! command -v hiker >/dev/null 2>&1; then "
    "printf '#!/bin/bash\\nexec python3 -m hiker.cli.main \"$@\"\\n' "
    "> /usr/local/bin/hiker && chmod +x /usr/local/bin/hiker; fi; "
    "true"
)

# In-repo claude settings skeleton: a template modelled on the host ~/.claude/settings.json
# but with **ANTHROPIC_* (key / base_url) stripped from env**. Only harmless preferences
# remain. Each run copies it to its own .agent-home/claude/settings.json at create time.
CLAUDE_SETTINGS_SKELETON = "infra/claude-settings.json"

# In-repo skills (submodules), **mounted for both CLIs**:
#   claude -> /root/.claude/skills/<name>
#   codex  -> $CODEX_HOME/skills/<name> (i.e. /root/.codex/skills/<name>)
#   agy    -> $HOME/.gemini/antigravity-cli/skills/<name>
# The two paths are each CLI's hard-coded user-level skill directory and are not shared.
# Originally only the claude one was mounted, so agents driven by the codex driver saw no
# skills at all (not even hiker-framework; submission strategy had to be learned from SPEC.md)
# - entire 10h runs went like that.
# Evidence: codex installs its own built-in skills under `$CODEX_HOME/skills/.system/`, and
# the skill-installer SKILL.md states "Installs into $CODEX_HOME/skills/<skill-name>".
#: Custom op source tree under the repo root (masked in the agent container).
OPS_DIR = "ops"

#: Skills recommended by the docs (the first three are optional submodules) plus the in-repo
#: one. Kept as the documented default set; what actually gets mounted is `installed_skills()`.
SKILLS = ("iket-profiling-skill", "KernelWiki", "ncu-report-skill", "hiker-framework")


def installed_skills(lab) -> List[str]:
    """Every directory under `<lab>/skills/` that holds a SKILL.md, sorted.

    Discovered rather than hard-coded so that the recommended submodules are optional (a
    missing one is simply not mounted -- docker would otherwise create an empty directory
    for the missing source) and any other open-source skill dropped into `skills/` is
    mounted for all three CLIs without a code change.
    """
    root = pathlib.Path(lab) / "skills"
    if not root.is_dir():
        return []
    names = sorted(d.name for d in root.iterdir() if (d / "SKILL.md").is_file())
    # Hide vendor skills that belong to *other* backends: each backend declares its own
    # directory names in ``AccelBackend.skills``; unknown/universal skills stay mounted.
    backend = _accel.detect()
    vendor_skills = set()
    for cls in _accel.BACKEND_CLASSES:
        vendor_skills.update(getattr(cls, "skills", ()) or ())
    keep = set(getattr(backend, "skills", ()) or ()) | {"hiker-framework"}
    return [n for n in names if n not in vendor_skills or n in keep]
SKILL_DIRS = ("/root/.claude/skills", "/root/.codex/skills",
              "/root/.gemini/antigravity-cli/skills")

# Shared auto-memory (see module docstring): the shared-memory directory under the repo root,
# and its mount point in the container. The mount point is also the `autoMemoryDirectory`
# written to settings.json (claude only honours this key in user-level settings and ignores
# it at project level - which suits us, since this run's settings.json is user-level).
SHARED_MEMORY_DIR = "shared-memory"
SHARED_MEMORY_TARGET = "/root/.claude/shared-memory"


#: Paths that are read-only inside the agent container: run-level (relative to the run dir)
#: and per-task (relative to the task dir).
RUN_READONLY = ("ledger", "state.json")
TASK_READONLY = ("ledger", "queue", "task")


def task_dirs(run_dir) -> List[pathlib.Path]:
    d = pathlib.Path(run_dir).resolve() / "tasks"
    return sorted(p for p in d.glob("*") if (p / "task" / "manifest.json").is_file())


def prepare_readonly(run_dir) -> None:
    """Create every read-only mount source (idempotent). The three queue states and the
    outbox are pre-created here too - once queue/ is read-only, `q.qdir()` inside the
    container can no longer create subdirectories."""
    run_dir = pathlib.Path(run_dir).resolve()
    (run_dir / "ledger").mkdir(parents=True, exist_ok=True)
    st = run_dir / "state.json"
    if not st.exists():   # RunState treats an empty object as "no state yet", same as no file
        st.write_text("{}\n")
    for d in task_dirs(run_dir):
        (d / "ledger").mkdir(exist_ok=True)
        for s in (_queue.PENDING, _queue.RUNNING, _queue.DONE):
            _queue.qdir(d, s)
        _outbox.ensure(d)


def protected_paths(run_dir) -> List[pathlib.Path]:
    run_dir = pathlib.Path(run_dir).resolve()
    out = [run_dir / x for x in RUN_READONLY]
    for d in task_dirs(run_dir):
        out += [d / x for x in TASK_READONLY]
    return out


def shared_memory_exposed(lab) -> List[pathlib.Path]:
    """Places inside the read-only repo-root mount where the shared memory is reachable: the
    shared-memory directory and its git dir (`.git/modules/shared-memory`, whose packed
    objects still reveal the content). Only existing ones are returned - to mask a path
    inside a read-only mount with an empty directory, the mount point must already exist;
    docker cannot create it."""
    lab = pathlib.Path(lab).resolve()
    cands = (lab / SHARED_MEMORY_DIR, lab / ".git" / "modules" / SHARED_MEMORY_DIR)
    return [p for p in cands if p.is_dir()]


def container_name(run_dir) -> str:
    """Deterministic container name: a given run dir always maps to the same name, for
    traceability and reuse."""
    h = hashlib.sha1(str(pathlib.Path(run_dir).resolve()).encode()).hexdigest()[:12]
    return f"hiker-run-{h}"


def _image() -> str:
    return _runner.agent_image()


def build_run_argv(
    name: str,
    run_dir,
    *,
    lab,
    bench_repo,
    sock_dir: str = "/tmp/hiker-gpu",
    image: Optional[str] = None,
    proxy: Optional[str] = None,
    readonly: Optional[List[pathlib.Path]] = None,
    memory_sharing: bool = False,
) -> List[str]:
    """Build the full `docker run` argv (pure function, easy to unit test).

    Paths are identical on both sides: host /a/b is /a/b in the container too, so absolute
    paths in prompts / SPEC.md work on both sides without translation. Mounts go from shallow
    to deep; docker sorts by destination depth itself, deeper mounts covering shallower ones
    - that is how $LAB/runs is masked to empty and this run's directory punched back in.
    """
    run_dir = pathlib.Path(run_dir).resolve()
    lab = pathlib.Path(lab).resolve()
    bench_repo = pathlib.Path(bench_repo).resolve()
    runs_root = lab / "runs"
    home = run_dir / ".agent-home"
    claude_home = home / "claude"
    codex_home = home / "codex"
    agy_home = home / "agy"
    runs_mask = home / "mask-runs"  # empty dir masking $LAB/runs to hide other runs
    memory_mask = home / "mask-shared-memory"  # empty dir masking repo-root shared memory when off
    ops_mask = home / "mask-ops"  # empty dir masking $LAB/ops (custom ops' baseline.py)

    backend = _accel.detect()
    has_bench = bench_repo.is_dir()
    # The SOL-ExecBench images require FLASHINFER_TRACE_DIR and the benchmark mount;
    # vendors whose images do not depend on them declare requires_bench_env = False.
    needs_bench = has_bench or backend.requires_bench_env
    argv: List[str] = [
        "docker", "run", "-d", "--name", name, "--ipc=host",
        "--ulimit", "memlock=-1", "--ulimit", "stack=67108864",
    ]
    if backend.agent_runtime:
        argv += ["--runtime", backend.agent_runtime]
    dns = os.environ.get("HIKER_AGENT_DNS") or backend.agent_dns
    if dns:
        argv += ["--dns", dns]
    if needs_bench:
        argv += ["-e", "FLASHINFER_TRACE_DIR=/sol-execbench/data/flashinfer-trace"]
    argv += ["-e", f"HIKER_ROOT={lab}"]
    if needs_bench:
        argv += ["-e", f"HIKER_BENCH_REPO={bench_repo}"]
    argv += [
        "-e", "HIKER_GPU_SOCKET=/var/run/hiker/gpu.sock",
        "-e", f"PYTHONPATH={lab}/src",
    ]
    if not backend.is_default:
        # the hiker CLI inside the agent container needs to know its card vendor
        # (images, profilers, visible-device variable); NVIDIA is the detection fallback
        argv += ["-e", f"HIKER_ACCEL={backend.name}"]
    _plugin_dirs = _accel.plugin_dirs()
    if _plugin_dirs:
        argv += ["-e", f"{_accel.PLUGIN_ENV}=" + os.pathsep.join(
            str(pathlib.Path(d).resolve()) for d in _plugin_dirs)]
    if proxy:
        # When the host can only reach the internet through a proxy, claude / codex in the
        # agent container must use it too to reach the model endpoint. Only env vars are
        # injected; the network stays bridge: the proxy address must be reachable from the
        # bridge (e.g. a forwarder on the docker0 gateway). **Do not switch to --network host
        # for this** - that would expose every service on the host's loopback to the agent.
        # gpu.sock is a unix socket and is unaffected.
        for k in ("HTTP_PROXY", "HTTPS_PROXY", "http_proxy", "https_proxy"):
            argv += ["-e", f"{k}={proxy}"]
        argv += ["-e", "NO_PROXY=localhost,127.0.0.1", "-e", "no_proxy=localhost,127.0.0.1"]
    argv += [
        # Code and benchmark repo are read-only
        "-v", f"{lab}:{lab}:ro",
    ]
    if needs_bench:
        argv += [
            "-v", f"{bench_repo}:{bench_repo}:ro",
            "-v", f"{bench_repo}:/sol-execbench:ro",
        ]
    argv += [
        # Hide other runs: mask all of runs/ with an empty dir, then mount this run's dir back
        # (writable). The mask must be writable, otherwise docker cannot create the sub-mount
        # point for this run's dir inside it. Anything written into the mask lands in this
        # run's private empty dir and still cannot see other runs.
        "-v", f"{runs_mask}:{runs_root}",
        "-v", f"{run_dir}:{run_dir}",
        # The only compute entry point (mount the directory, not gpu.sock itself)
        "-v", f"{sock_dir}:/var/run/hiker",
        # Both CLIs' homes live inside the run: settings.json / session jsonl / history are
        # all here and remain available for analysis after the container is destroyed.
        # **The host's ~/.claude is not mounted** (see module docstring).
        "-v", f"{claude_home}:/root/.claude",
        "-v", f"{codex_home}:/root/.codex",
        # agy keeps its whole state (settings, conversations, logs) under $HOME/.gemini
        # and offers no variable to move it, so the run-private directory goes there.
        "-v", f"{agy_home}:/root/.gemini",
    ]
    # Ledger / queue / task spec / run state: read-only overlays on the writable run dir
    # (see module docstring)
    for p in (protected_paths(run_dir) if readonly is None else readonly):
        argv += ["--mount", f"type=bind,source={p},target={p},readonly"]
    # Skills are mounted **after** the session dirs: /root/.codex/skills/<n> is deeper than
    # /root/.codex, and docker sorts by destination depth, deeper on top (the order itself
    # doesn't affect the result; it's placed later only so it reads as "lay down home, then
    # add skills").
    mounted_skills = set(installed_skills(lab))
    for d in SKILL_DIRS:
        for s in mounted_skills:
            argv += ["-v", f"{lab}/skills/{s}:{d}/{s}:ro"]
    # External vendor skill directories (plugin-provided): each source is one skill dir
    # holding SKILL.md, mounted under its basename for every CLI.
    for src in getattr(backend, "skill_sources", ()) or ():
        p = pathlib.Path(os.path.expanduser(str(src)))
        if not (p.is_dir() and (p / "SKILL.md").is_file()):
            continue
        name = p.name
        if name in mounted_skills:
            continue
        mounted_skills.add(name)
        for d in SKILL_DIRS:
            argv += ["-v", f"{p.resolve()}:{d}/{name}:ro"]
    # External accelerator plugin directories must be visible inside the container so its
    # hiker CLI loads the same backends as the host.
    for d in _plugin_dirs:
        pd = pathlib.Path(d).resolve()
        if lab == pd or lab in pd.parents:
            continue   # already covered by the read-only lab mount
        argv += ["-v", f"{pd}:{pd}:ro"]
    if memory_sharing:
        # Writable: memories the agent records land directly in the host's shared-memory
        # directory (persistent, reviewable). Use --mount: a missing source errors out instead
        # of -v silently creating an empty dir = silently shipping an empty memory.
        argv += ["--mount",
                 f"type=bind,source={lab / SHARED_MEMORY_DIR},target={SHARED_MEMORY_TARGET}"]
    else:
        for p in shared_memory_exposed(lab):
            argv += ["--mount", f"type=bind,source={memory_mask},target={p},readonly"]
    # Custom ops: the agent gets its task's problem files staged into task/problem/; the
    # source tree under $LAB/ops also holds each op's baseline.py, which is the yardstick,
    # not a hint - so mask the whole tree.
    if (lab / OPS_DIR).is_dir():
        argv += ["--mount", f"type=bind,source={ops_mask},target={lab / OPS_DIR},readonly"]
    argv += [
        image or _image(), "sleep", "infinity",
    ]
    return argv


def agent_home_dirs(run_dir) -> Dict[str, pathlib.Path]:
    """Directory layout of this run's session artifacts (created at create time, read later
    by step_curve)."""
    home = pathlib.Path(run_dir).resolve() / ".agent-home"
    return {
        "home": home,
        # The container's /root/.claude: settings.json (private to this run) + session jsonl
        "claude": home / "claude",
        "claude_projects": home / "claude" / "projects",
        "codex": home / "codex",
        # codex's user-level skill dir ($CODEX_HOME/skills). Pre-created so docker doesn't
        # have to make mount points on the fly inside an rw parent mount; codex's own
        # built-in skills land in the sibling .system/.
        "codex_skills": home / "codex" / "skills",
        # agy's $HOME/.gemini: settings.json, conversations/, cli.log
        "agy": home / "agy",
        "agy_skills": home / "agy" / "antigravity-cli" / "skills",
        "mask_runs": home / "mask-runs",
        "mask_shared_memory": home / "mask-shared-memory",
        "mask_ops": home / "mask-ops",
    }


def write_run_claude_settings(run_dir, lab) -> Optional[pathlib.Path]:
    """Copy the in-repo skeleton to this run's private claude settings.json (no-op if it exists).

    The skeleton **deliberately has no env.ANTHROPIC_BASE_URL / ANTHROPIC_AUTH_TOKEN** -
    the settings env section overrides process environment variables (verified), so keeping
    them would let host credentials displace the provider declared in run.yaml. key / url
    are always injected by the driver via `docker exec -e` from run.yaml + secrets.env; no
    secrets are written to disk here.
    """
    dest = agent_home_dirs(run_dir)["claude"] / "settings.json"
    if dest.exists():          # per-run hand edits allowed; re-runs don't overwrite
        return dest
    src = pathlib.Path(lab).resolve() / CLAUDE_SETTINGS_SKELETON
    if not src.exists():
        return None
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_text(src.read_text())
    return dest


def apply_memory_setting(run_dir, on: bool) -> pathlib.Path:
    """Write / remove `autoMemoryDirectory` in this run's settings.json per `memory_sharing`
    (idempotent).

    Called on every create: if the switch changes when the same run is re-run, this follows.
    When off, only **the value we wrote** is removed; a different directory configured by
    hand is left alone. If the file doesn't exist (skeleton missing) and on, a new file
    containing only this key is created.
    """
    dest = agent_home_dirs(run_dir)["claude"] / "settings.json"
    data = json.loads(dest.read_text()) if dest.exists() else {}
    before = dict(data)
    if on:
        data["autoMemoryDirectory"] = SHARED_MEMORY_TARGET
    elif data.get("autoMemoryDirectory") == SHARED_MEMORY_TARGET:
        del data["autoMemoryDirectory"]
    if data != before:
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n")
    return dest


def _resolve_bench_repo(explicit, lab: pathlib.Path) -> pathlib.Path:
    """The benchmark tree mounted in the container must be the same tree the host-side
    evaluation reads, otherwise the specs / workload lists the agent sees won't match the
    official evaluation. Precedence: explicit argument > `HIKER_BENCH_REPO` > submodule
    `bench_repo/`.

    **These three must match `util.bench_repo()` one for one** - that is the same precedence
    the host-side evaluation uses. The last fallback here used to be the sibling directory
    `<parent of lab>/SOL-ExecBench` while util used `bench_repo/`: with HIKER_BENCH_REPO unset
    on both sides, the host evaluated one tree and the container mounted another - exactly
    what the first sentence of this docstring guards against. With the default now on the
    submodule, `git submodule update --init` + downloading data into `bench_repo/data/` is
    enough to run, with no sibling directory outside the repo and no environment variable.
    """
    if explicit:
        return pathlib.Path(explicit).resolve()
    env = os.environ.get("HIKER_BENCH_REPO")
    if env:
        return pathlib.Path(env).resolve()
    return (lab / "bench_repo").resolve()


class ContainerManager:
    """Lifecycle of one run's agent container. Called by the launcher at run start/end."""

    def __init__(self, run_dir, *, lab=None, bench_repo=None,
                 sock_dir: Optional[str] = None, image: Optional[str] = None,
                 log=None, memory_sharing: bool = False):
        self.run_dir = pathlib.Path(run_dir).resolve()
        self.memory_sharing = bool(memory_sharing)
        self.lab = pathlib.Path(lab).resolve() if lab else self.run_dir.parents[1]
        self.bench_repo = _resolve_bench_repo(bench_repo, self.lab)
        self.sock_dir = sock_dir or os.environ.get("HIKER_GPU_SOCK_DIR", "/tmp/hiker-gpu")
        self.image = image or _image()
        # Optional: outbound proxy for the agent container (see build_run_argv).
        # Unset = unchanged behavior.
        self.proxy = os.environ.get("HIKER_AGENT_PROXY") or None
        self.name = container_name(self.run_dir)
        self._log = log or (lambda m: None)

    def _run(self, argv: List[str], timeout: float = 120) -> subprocess.CompletedProcess:
        return subprocess.run(argv, capture_output=True, text=True, timeout=timeout)

    def exists(self) -> bool:
        p = self._run(["docker", "ps", "-aq", "--filter", f"name=^{self.name}$"])
        return bool(p.stdout.strip())

    def create(self) -> str:
        """(Idempotent) create the container and apply the runtime patch. Returns its name."""
        for d in agent_home_dirs(self.run_dir).values():
            d.mkdir(parents=True, exist_ok=True)
        settings = write_run_claude_settings(self.run_dir, self.lab)
        if settings is None:
            self._log(f"WARNING: {self.lab / CLAUDE_SETTINGS_SKELETON} not found; "
                      f"claude in this run will use default settings (key/url are unaffected: "
                      f"the driver injects them as environment variables)")
        if self.memory_sharing:
            shared = self.lab / SHARED_MEMORY_DIR
            # An empty shared-memory directory would mean silently shipping an empty memory;
            # refuse to start instead
            if not (shared.is_dir() and any(shared.iterdir())):
                raise RuntimeError(
                    f"memory_sharing: on, but shared memory {shared} is missing or empty; "
                    f"populate {SHARED_MEMORY_DIR}/ or set memory_sharing: off")
            # Create the mount point as the host user first: if docker creates it, it's
            # root-owned and can't be removed later
            (agent_home_dirs(self.run_dir)["claude"] / "shared-memory").mkdir(exist_ok=True)
        apply_memory_setting(self.run_dir, self.memory_sharing)
        pathlib.Path(self.sock_dir).mkdir(parents=True, exist_ok=True)
        prepare_readonly(self.run_dir)
        # Remove any leftover container of the same name (when re-running the same run)
        self._run(["docker", "rm", "-f", self.name])
        argv = build_run_argv(
            self.name, self.run_dir, lab=self.lab, bench_repo=self.bench_repo,
            sock_dir=self.sock_dir, image=self.image, proxy=self.proxy,
            memory_sharing=self.memory_sharing,
        )
        p = self._run(argv)
        if p.returncode != 0:
            raise RuntimeError(f"docker run failed ({self.name}): {p.stderr.strip()[:500]}")
        setup = self._run(["docker", "exec", self.name, "bash", "-c", _SETUP])
        if setup.returncode != 0:
            self._log(f"container {self.name} runtime patch exited non-zero: "
                      f"{setup.stderr.strip()[:200]}")
        memory = (f"on -> {SHARED_MEMORY_TARGET} (claude only)" if self.memory_sharing
                  else "off")
        self._log(f"agent container created {self.name} (image={self.image}, "
                  f"{len(protected_paths(self.run_dir))} read-only overlays, "
                  f"shared memory {memory})")
        return self.name

    def reap_agents(self) -> None:
        """Gently reap agent processes in the container before destroying it (rm -f kills
        them too; this step only keeps the logs clean)."""
        cmd = ("pkill -f 'claude --model'; pkill -f 'codex exec'; "
               "pkill -f 'agy --model'; true")
        with contextlib.suppress(OSError, subprocess.SubprocessError):
            self._run(["docker", "exec", self.name, "bash", "-c", cmd], timeout=30)

    def destroy(self) -> None:
        """`docker rm -f` takes the container and every agent process in it in one go."""
        try:
            self.reap_agents()
            self._run(["docker", "rm", "-f", self.name])
            self._log(f"agent container destroyed {self.name}")
        except (OSError, subprocess.SubprocessError) as e:
            self._log(f"error destroying container {self.name} (ignored): {e}")


def _run_memory_sharing(run_dir) -> bool:
    """Debug containers started by hand also follow run.yaml's `memory_sharing`, like the
    launcher's."""
    import yaml

    from ..orchestrator.plan import parse_switch  # lazy: no module-level dep on orchestrator
    f = pathlib.Path(run_dir) / "run.yaml"
    cfg = (yaml.safe_load(f.read_text()) or {}) if f.is_file() else {}
    return parse_switch(cfg.get("memory_sharing"), key="memory_sharing")


def _main(argv: Optional[List[str]] = None) -> int:
    """Manual lifecycle: python -m hiker.infra.container {create|destroy|name} <run_dir>."""
    import argparse
    ap = argparse.ArgumentParser(
        description="Manual agent container lifecycle (normally managed by the launcher)")
    ap.add_argument("action", choices=["create", "destroy", "name"])
    ap.add_argument("run_dir")
    a = ap.parse_args(argv)
    mgr = ContainerManager(a.run_dir, log=lambda m: print(m, flush=True),
                           memory_sharing=_run_memory_sharing(a.run_dir))
    if a.action == "name":
        print(mgr.name)
    elif a.action == "create":
        print(mgr.create())
    else:
        mgr.destroy()
    return 0


if __name__ == "__main__":
    raise SystemExit(_main())
