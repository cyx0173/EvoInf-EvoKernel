from __future__ import annotations

import json
import pathlib
import subprocess

import pytest

from hiker.infra import container as C


def test_container_name_deterministic(tmp_path):
    n1 = C.container_name(tmp_path)
    n2 = C.container_name(tmp_path)
    assert n1 == n2
    assert n1.startswith("hiker-run-")
    assert len(n1) == len("hiker-run-") + 12
    assert C.container_name(tmp_path / "other") != n1


def test_image_env_override(monkeypatch):
    monkeypatch.delenv("HIKER_AGENT_IMAGE", raising=False)
    assert C._image() == C.DEFAULT_IMAGE
    monkeypatch.setenv("HIKER_AGENT_IMAGE", "custom:tag")
    assert C._image() == "custom:tag"


def test_agent_and_eval_images_are_split_and_pinned(monkeypatch):
    """The agent workspace and gpu-run dev commands use the agent image, evaluation uses the
    eval image, and the two **must differ**.

    Split in two because IKET only exists in CuTe DSL >=4.6 while the official eval stack
    pins 4.4.2. Two invariants:
      * the workspace container's default image == the gpu-run dev command image (what gets
        profiled is exactly what was written in the workspace);
      * default tags are version strings, never latest - latest was once silently overwritten
        by an outside build, after which every Triton solution in selftest/submit crashed on
        launch.
    """
    from hiker.gpu_runner import runner as R
    for k in ("HIKER_AGENT_IMAGE", "HIKER_EVAL_IMAGE", "HIKER_EXEC_IMAGE"):
        monkeypatch.delenv(k, raising=False)
    assert C.DEFAULT_IMAGE == R.DEFAULT_AGENT_IMAGE == R.image(R.PURPOSE_DEV) == C._image()
    assert R.image(R.PURPOSE_EVAL) == R.DEFAULT_EVAL_IMAGE != R.DEFAULT_AGENT_IMAGE
    assert R.image() == R.DEFAULT_EVAL_IMAGE  # default purpose = eval (the safer side)
    for img in (R.DEFAULT_AGENT_IMAGE, R.DEFAULT_EVAL_IMAGE):
        assert not img.endswith(":latest") and ":" in img
    assert "iket" in R.DEFAULT_AGENT_IMAGE and "cutedsl4.6" in R.DEFAULT_AGENT_IMAGE
    assert "iket" not in R.DEFAULT_EVAL_IMAGE and "cutedsl4.4.2" in R.DEFAULT_EVAL_IMAGE
    # The host can override each one (clients can't: the protocol has purpose, not image)
    monkeypatch.setenv("HIKER_EVAL_IMAGE", "e:1")
    monkeypatch.setenv("HIKER_AGENT_IMAGE", "a:1")
    assert (R.image(R.PURPOSE_EVAL), R.image(R.PURPOSE_DEV), C._image()) == ("e:1", "a:1", "a:1")
    # The legacy HIKER_EXEC_IMAGE variable is ignored, with just a warning
    monkeypatch.setenv("HIKER_EXEC_IMAGE", "hiker-agent:latest")
    assert R.image(R.PURPOSE_EVAL) == "e:1"
    assert "HIKER_EXEC_IMAGE" in (R.legacy_env_warning() or "")
    monkeypatch.delenv("HIKER_EXEC_IMAGE")
    assert R.legacy_env_warning() is None


def test_agent_home_dirs(tmp_path):
    d = C.agent_home_dirs(tmp_path)
    assert d["home"].name == ".agent-home"
    assert d["claude"] == d["home"] / "claude"
    assert d["claude_projects"] == d["home"] / "claude" / "projects"
    assert d["codex"] == d["home"] / "codex"
    assert d["codex_skills"] == d["home"] / "codex" / "skills"
    assert d["agy"] == d["home"] / "agy"
    assert d["agy_skills"] == d["home"] / "agy" / "antigravity-cli" / "skills"
    assert d["mask_runs"] == d["home"] / "mask-runs"


def test_build_run_argv_security_and_mounts(tmp_path):
    lab = tmp_path / "lab"
    (lab / "runs").mkdir(parents=True)
    run_dir = lab / "runs" / "r1"
    run_dir.mkdir()
    bench = tmp_path / "SOL-ExecBench"
    bench.mkdir()
    argv = C.build_run_argv("hiker-run-x", run_dir, lab=lab, bench_repo=bench)
    joined = " ".join(argv)
    # Security boundary: no GPU, no docker.sock
    assert "--gpus" not in argv
    assert "docker.sock" not in joined
    # No privileges, network on (claude / codex must reach the model endpoint):
    # root+SYS_ADMIN is only for gpu-run dev exec containers
    for bad in ("--user", "--cap-add", "--privileged", "--network"):
        assert bad not in argv
    # Code is read-only
    assert f"{lab}:{lab}:ro" in argv
    # Hide other runs: the mask mount comes before run_dir (docker sorts by destination depth)
    mask_i = argv.index(f"{run_dir / '.agent-home' / 'mask-runs'}:{lab / 'runs'}")
    rundir_i = argv.index(f"{run_dir}:{run_dir}")
    assert mask_i < rundir_i
    # gpu.sock directory mount + image followed by sleep infinity at the end
    assert "/tmp/hiker-gpu:/var/run/hiker" in argv
    assert argv[-2:] == ["sleep", "infinity"]
    assert argv[:4] == ["docker", "run", "-d", "--name"]


def test_build_run_argv_never_mounts_host_claude(tmp_path):
    """The host ~/.claude must never enter the container: its settings.json has key/base_url,
    which override the provider declared in run.yaml (verified), and projects/ holds the
    transcripts of every host session. The container's /root/.claude may only be this run's
    private .agent-home/claude/."""
    lab = tmp_path / "lab"
    (lab / "runs").mkdir(parents=True)
    run_dir = lab / "runs" / "r1"
    run_dir.mkdir()
    argv = C.build_run_argv("n", run_dir, lab=lab, bench_repo=tmp_path / "b")
    joined = " ".join(argv)
    assert "/host-claude" not in joined
    assert f"{run_dir / '.agent-home' / 'claude'}:/root/.claude" in argv
    # The only source mapped to /root/.claude must be under the run directory
    srcs = [a.split(":")[0] for a in argv if a.endswith(":/root/.claude")]
    assert srcs and all(str(run_dir) in s for s in srcs)


def test_write_run_claude_settings_has_no_credentials(tmp_path):
    """The skeleton must not carry key / base_url - the settings env section overrides
    process env vars."""
    lab = tmp_path / "lab"
    (lab / "infra").mkdir(parents=True)
    (lab / C.CLAUDE_SETTINGS_SKELETON).write_text(
        '{"env": {"CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC": "1"}, "theme": "dark"}')
    run_dir = lab / "runs" / "r1"
    run_dir.mkdir(parents=True)
    dest = C.write_run_claude_settings(run_dir, lab)
    assert dest == run_dir / ".agent-home" / "claude" / "settings.json"
    data = json.loads(dest.read_text())
    assert not [k for k in data.get("env", {}) if k.startswith("ANTHROPIC")]
    # Not overwritten if it exists (allows per-run hand edits / re-running the same run)
    dest.write_text('{"theme": "light"}')
    C.write_run_claude_settings(run_dir, lab)
    assert json.loads(dest.read_text())["theme"] == "light"


def test_write_run_claude_settings_missing_skeleton(tmp_path):
    lab = tmp_path / "lab"
    run_dir = lab / "runs" / "r1"
    run_dir.mkdir(parents=True)
    assert C.write_run_claude_settings(run_dir, lab) is None


def test_repo_skeleton_carries_no_secrets():
    """The in-repo skeleton itself must be clean too (it is copied into every run)."""
    import hiker
    lab = pathlib.Path(hiker.__file__).resolve().parents[2]
    data = json.loads((lab / C.CLAUDE_SETTINGS_SKELETON).read_text())
    assert not [k for k in data.get("env", {}) if k.startswith("ANTHROPIC")]
    assert "sk-" not in json.dumps(data)


def test_build_run_argv_custom_image(tmp_path):
    lab = tmp_path / "lab"
    (lab / "runs").mkdir(parents=True)
    argv = C.build_run_argv("n", lab / "runs" / "r", lab=lab,
                            bench_repo=tmp_path / "b", image="img:1")
    assert "img:1" in argv


def test_build_run_argv_mounts_skills_for_every_cli(tmp_path):
    """Each CLI reads its own user-level skill dir: claude reads ~/.claude/skills, codex
    reads $CODEX_HOME/skills, agy reads $HOME/.gemini/antigravity-cli/skills. Mounting
    only one of them leaves the other drivers with no skills at all."""
    lab = tmp_path / "lab"
    (lab / "runs").mkdir(parents=True)
    run_dir = lab / "runs" / "r1"
    run_dir.mkdir()
    for s in (*C.SKILLS, "some-third-party-skill"):
        (lab / "skills" / s).mkdir(parents=True)
        (lab / "skills" / s / "SKILL.md").write_text("x")
    (lab / "skills" / "no-skill-md").mkdir()
    argv = C.build_run_argv("n", run_dir, lab=lab, bench_repo=tmp_path / "b")
    assert not any("no-skill-md" in a for a in argv)
    for skill in (*C.SKILLS, "some-third-party-skill"):
        for d in ("/root/.claude/skills", "/root/.codex/skills",
                  "/root/.gemini/antigravity-cli/skills"):
            assert f"{lab}/skills/{skill}:{d}/{skill}:ro" in argv
    assert len(C.SKILL_DIRS) == 3
    assert set(C.SKILLS) == {"iket-profiling-skill", "KernelWiki",
                             "ncu-report-skill", "hiker-framework"}
    # Skill mounts must come before the image name (argv ends with image + start command)
    assert argv[-2:] == ["sleep", "infinity"]


def test_setup_creates_every_cli_skill_dir():
    assert "/root/.codex/skills" in C._SETUP
    assert "/root/.gemini/antigravity-cli/skills" in C._SETUP


def test_build_run_argv_mounts_agy_home(tmp_path):
    """agy keeps its state under $HOME/.gemini and has no variable to move it, so the
    run-private .agent-home/agy must land exactly there -- otherwise every run would
    share (and leak) one conversation store baked into the image."""
    lab = tmp_path / "lab"
    (lab / "runs").mkdir(parents=True)
    run_dir = lab / "runs" / "r1"
    run_dir.mkdir()
    argv = C.build_run_argv("n", run_dir, lab=lab, bench_repo=tmp_path / "b")
    assert f"{run_dir}/.agent-home/agy:/root/.gemini" in argv


class _FakeRun:
    def __init__(self):
        self.calls = []
        self.rc = 0
        self.exists_out = ""

    def __call__(self, argv, timeout=120):
        self.calls.append(argv)
        out = ""
        if argv[:3] == ["docker", "ps", "-aq"]:
            out = self.exists_out
        return subprocess.CompletedProcess(argv, self.rc, out, "err-text")


def _mgr(tmp_path, fake):
    lab = tmp_path / "lab"
    (lab / "runs").mkdir(parents=True)
    run_dir = lab / "runs" / "r1"
    run_dir.mkdir()
    mgr = C.ContainerManager(run_dir, lab=lab, bench_repo=tmp_path / "b",
                             sock_dir=str(tmp_path / "sock"), image="img:1",
                             log=lambda m: None)
    mgr._run = fake
    return mgr


def test_manager_defaults(tmp_path, monkeypatch):
    monkeypatch.delenv("HIKER_BENCH_REPO", raising=False)
    lab = tmp_path / "lab"
    (lab / "runs").mkdir(parents=True)
    run_dir = lab / "runs" / "r1"
    run_dir.mkdir()
    mgr = C.ContainerManager(run_dir)
    assert mgr.lab == lab
    assert mgr.bench_repo == (lab / "bench_repo").resolve()
    assert mgr.name == C.container_name(run_dir)


def test_manager_bench_repo_default_matches_util(tmp_path, monkeypatch):
    """The two fallbacks must agree: benchmark tree mounted in the container == tree read
    by the host-side evaluation.

    With HIKER_BENCH_REPO unset, `container._resolve_bench_repo` and `util.bench_repo()`
    must both land on the submodule `bench_repo/`. The former used to fall back to the
    sibling directory `../SOL-ExecBench` outside the repo, so on the most common path
    ("neither side sets the variable") the host evaluated one tree and the container mounted
    another - the specs the agent saw and the benchmark the official evaluation read could
    differ.
    """
    from hiker import util

    monkeypatch.delenv("HIKER_BENCH_REPO", raising=False)
    lab = tmp_path / "lab"
    (lab / "runs" / "r1").mkdir(parents=True)
    monkeypatch.setattr(util, "repo_root", lambda: lab)
    assert C.ContainerManager(lab / "runs" / "r1").bench_repo == util.bench_repo().resolve()


def test_manager_bench_repo_follows_env(tmp_path, monkeypatch):
    """The tree mounted in the container must match host-side util.bench_repo() (same env var)."""
    lab = tmp_path / "lab"
    (lab / "runs" / "r1").mkdir(parents=True)
    other = tmp_path / "elsewhere" / "SOL-ExecBench"
    other.mkdir(parents=True)
    monkeypatch.setenv("HIKER_BENCH_REPO", str(other))
    assert C.ContainerManager(lab / "runs" / "r1").bench_repo == other.resolve()
    # An explicit argument beats the environment variable
    explicit = tmp_path / "explicit"
    mgr = C.ContainerManager(lab / "runs" / "r1", bench_repo=explicit)
    assert mgr.bench_repo == explicit.resolve()


def test_manager_create_success(tmp_path):
    fake = _FakeRun()
    mgr = _mgr(tmp_path, fake)
    (mgr.lab / "infra").mkdir(parents=True, exist_ok=True)
    (mgr.lab / C.CLAUDE_SETTINGS_SKELETON).write_text('{"theme": "dark"}')
    name = mgr.create()
    assert name == mgr.name
    # Session dirs created
    assert (mgr.run_dir / ".agent-home" / "codex").exists()
    # This run's private claude settings in place (no credentials)
    assert (mgr.run_dir / ".agent-home" / "claude" / "settings.json").exists()
    # First rm -f leftovers, then docker run, then exec setup
    assert any(c[:3] == ["docker", "rm", "-f"] for c in fake.calls)
    assert any(c[:3] == ["docker", "run", "-d"] for c in fake.calls)


def test_manager_create_without_skeleton_warns(tmp_path):
    """A missing skeleton must not block container creation: key/url never depended on it."""
    fake = _FakeRun()
    logs = []
    mgr = _mgr(tmp_path, fake)
    mgr._log = logs.append
    mgr.create()
    assert any("default settings" in m for m in logs)


def test_manager_create_failure_raises(tmp_path):
    fake = _FakeRun()
    mgr = _mgr(tmp_path, fake)

    def failing(argv, timeout=120):
        fake.calls.append(argv)
        rc = 1 if argv[:3] == ["docker", "run", "-d"] else 0
        return subprocess.CompletedProcess(argv, rc, "", "boom")
    mgr._run = failing
    with pytest.raises(RuntimeError):
        mgr.create()


def test_manager_exists(tmp_path):
    fake = _FakeRun()
    mgr = _mgr(tmp_path, fake)
    assert not mgr.exists()
    fake.exists_out = "deadbeef\n"
    assert mgr.exists()


def test_manager_destroy(tmp_path):
    fake = _FakeRun()
    mgr = _mgr(tmp_path, fake)
    mgr.destroy()
    assert any(c[:3] == ["docker", "rm", "-f"] for c in fake.calls)
    # reap runs first
    assert any("pkill" in " ".join(c) for c in fake.calls)


def test_main_cli(tmp_path, monkeypatch, capsys):
    lab = tmp_path / "lab"
    (lab / "runs").mkdir(parents=True)
    run_dir = lab / "runs" / "r1"
    run_dir.mkdir()
    rc = C._main(["name", str(run_dir)])
    assert rc == 0
    assert C.container_name(run_dir) in capsys.readouterr().out

    created = {}
    monkeypatch.setattr(C.ContainerManager, "create",
                        lambda self: created.setdefault("c", self.name))
    assert C._main(["create", str(run_dir)]) == 0
    destroyed = {}
    monkeypatch.setattr(C.ContainerManager, "destroy", lambda self: destroyed.setdefault("d", 1))
    assert C._main(["destroy", str(run_dir)]) == 0
    assert destroyed["d"] == 1


def test_build_run_argv_proxy_is_opt_in_and_keeps_bridge(tmp_path):
    """The proxy is injected only when given explicitly; either way, never switch to host
    networking."""
    lab = tmp_path / "lab"
    run_dir = lab / "runs" / "r"
    run_dir.mkdir(parents=True)
    plain = C.build_run_argv("n", run_dir, lab=lab, bench_repo=tmp_path / "b")
    assert not any("PROXY=" in a.upper() for a in plain)
    p = "http://172.17.0.1:3128"
    argv = C.build_run_argv("n", run_dir, lab=lab, bench_repo=tmp_path / "b", proxy=p)
    for k in ("HTTP_PROXY", "HTTPS_PROXY", "http_proxy", "https_proxy"):
        assert f"{k}={p}" in argv
    assert "NO_PROXY=localhost,127.0.0.1" in argv
    for a in (plain, argv):
        assert not any(x.startswith(("--network", "--net")) for x in a)
        assert a[-2:] == ["sleep", "infinity"]


def test_manager_reads_agent_proxy_env(tmp_path, monkeypatch):
    run_dir = tmp_path / "lab" / "runs" / "r"
    run_dir.mkdir(parents=True)
    monkeypatch.delenv("HIKER_AGENT_PROXY", raising=False)
    assert C.ContainerManager(run_dir).proxy is None
    monkeypatch.setenv("HIKER_AGENT_PROXY", "http://172.17.0.1:3128")
    assert C.ContainerManager(run_dir).proxy == "http://172.17.0.1:3128"


# ---- Shared auto-memory (run.yaml memory_sharing: on|off) ----

def _lab_with_shared_memory(tmp_path, *, gitdir=True, content=True):
    lab = tmp_path / "lab"
    run_dir = lab / "runs" / "r1"
    run_dir.mkdir(parents=True)
    sm = lab / C.SHARED_MEMORY_DIR
    sm.mkdir()
    if content:
        (sm / "MEMORY.md").write_text("- [x](x.md) - y\n")
    if gitdir:
        (lab / ".git" / "modules" / C.SHARED_MEMORY_DIR).mkdir(parents=True)
    return lab, run_dir


def test_agent_home_dirs_has_shared_memory_mask(tmp_path):
    d = C.agent_home_dirs(tmp_path)
    assert d["mask_shared_memory"] == d["home"] / "mask-shared-memory"


def test_memory_sharing_on_mounts_submodule_rw_into_claude_home(tmp_path):
    """on: repo-root shared-memory/ is mounted **writable** at a fixed spot under claude
    home, and no empty-dir mask is added."""
    lab, run_dir = _lab_with_shared_memory(tmp_path)
    argv = C.build_run_argv("n", run_dir, lab=lab, bench_repo=tmp_path / "b",
                            memory_sharing=True)
    spec = (f"type=bind,source={lab.resolve() / 'shared-memory'},"
            f"target={C.SHARED_MEMORY_TARGET}")
    assert spec in argv and argv[argv.index(spec) - 1] == "--mount"
    assert C.SHARED_MEMORY_TARGET == "/root/.claude/shared-memory"
    assert not any("mask-shared-memory" in a for a in argv)
    assert argv[-2:] == ["sleep", "infinity"]


def test_memory_sharing_off_masks_submodule_and_its_gitdir(tmp_path):
    """off: shared memory is not mounted, and both the directory and its git objects in the
    read-only repo-root mount are masked with empty dirs - otherwise the agent could still
    browse them, and "not mounted" would be a lie."""
    lab, run_dir = _lab_with_shared_memory(tmp_path)
    argv = C.build_run_argv("n", run_dir, lab=lab, bench_repo=tmp_path / "b")
    mask = run_dir.resolve() / ".agent-home" / "mask-shared-memory"
    for p in (lab.resolve() / "shared-memory",
              lab.resolve() / ".git" / "modules" / "shared-memory"):
        assert f"type=bind,source={mask},target={p},readonly" in argv
    assert not any(C.SHARED_MEMORY_TARGET in a for a in argv)


def test_memory_sharing_off_without_submodule_adds_no_mask(tmp_path):
    """A nonexistent mount point can't be masked inside a read-only mount (docker can't
    create it), and needn't be."""
    lab = tmp_path / "lab"
    run_dir = lab / "runs" / "r1"
    run_dir.mkdir(parents=True)
    assert C.shared_memory_exposed(lab) == []
    argv = C.build_run_argv("n", run_dir, lab=lab, bench_repo=tmp_path / "b")
    assert not any("shared-memory" in a for a in argv)


def test_apply_memory_setting_on_off_is_idempotent_and_keeps_other_keys(tmp_path):
    run_dir = tmp_path / "r"
    dest = C.agent_home_dirs(run_dir)["claude"] / "settings.json"
    dest.parent.mkdir(parents=True)
    dest.write_text('{"theme": "dark"}')
    C.apply_memory_setting(run_dir, True)
    assert json.loads(dest.read_text()) == {
        "theme": "dark", "autoMemoryDirectory": C.SHARED_MEMORY_TARGET}
    C.apply_memory_setting(run_dir, True)    # idempotent
    assert json.loads(dest.read_text())["autoMemoryDirectory"] == C.SHARED_MEMORY_TARGET
    C.apply_memory_setting(run_dir, False)   # same run re-run with off: removed
    assert json.loads(dest.read_text()) == {"theme": "dark"}


def test_apply_memory_setting_off_leaves_custom_dir_and_missing_file_alone(tmp_path):
    run_dir = tmp_path / "r"
    dest = C.agent_home_dirs(run_dir)["claude"] / "settings.json"
    C.apply_memory_setting(run_dir, False)   # no file + off: nothing written
    assert not dest.exists()
    dest.parent.mkdir(parents=True)
    dest.write_text('{"autoMemoryDirectory": "~/my-mem"}')
    C.apply_memory_setting(run_dir, False)   # a different hand-configured dir is left alone
    assert json.loads(dest.read_text()) == {"autoMemoryDirectory": "~/my-mem"}


def _mgr_with_memory(tmp_path, fake, **kw):
    lab, run_dir = _lab_with_shared_memory(tmp_path, **kw)
    (lab / "infra").mkdir()
    (lab / C.CLAUDE_SETTINGS_SKELETON).write_text('{"theme": "dark"}')
    mgr = C.ContainerManager(run_dir, lab=lab, bench_repo=tmp_path / "b",
                             sock_dir=str(tmp_path / "sock"), image="img:1",
                             log=lambda m: None, memory_sharing=True)
    mgr._run = fake
    return mgr


def test_manager_create_memory_on(tmp_path):
    fake = _FakeRun()
    mgr = _mgr_with_memory(tmp_path, fake)
    mgr.create()
    claude = mgr.run_dir / ".agent-home" / "claude"
    # Mount point pre-created as the host user (if docker creates it, it is root-owned)
    assert (claude / "shared-memory").is_dir()
    settings = json.loads((claude / "settings.json").read_text())
    assert settings == {"theme": "dark", "autoMemoryDirectory": C.SHARED_MEMORY_TARGET}
    run_argv = next(c for c in fake.calls if c[:3] == ["docker", "run", "-d"])
    assert any(a.endswith(f"target={C.SHARED_MEMORY_TARGET}") for a in run_argv)


@pytest.mark.parametrize("kw", [{"content": False}, {"missing": True}])
def test_manager_create_memory_on_fails_closed_without_submodule(tmp_path, kw):
    """shared-memory directory empty or missing: refuse to start rather than silently ship
    an empty memory."""
    fake = _FakeRun()
    mgr = _mgr_with_memory(tmp_path, fake, content=kw.get("content", True))
    if kw.get("missing"):
        import shutil
        shutil.rmtree(mgr.lab / C.SHARED_MEMORY_DIR)
    with pytest.raises(RuntimeError, match="memory_sharing"):
        mgr.create()
    assert not any(c[:3] == ["docker", "run", "-d"] for c in fake.calls)


def test_manager_create_memory_off_scrubs_stale_setting(tmp_path):
    """Same run re-run first on, then off: that key must be removed from settings.json."""
    fake = _FakeRun()
    mgr = _mgr_with_memory(tmp_path, fake)
    mgr.create()
    mgr.memory_sharing = False
    mgr.create()
    settings = json.loads((mgr.run_dir / ".agent-home" / "claude" / "settings.json").read_text())
    assert "autoMemoryDirectory" not in settings
    last_run = [c for c in fake.calls if c[:3] == ["docker", "run", "-d"]][-1]
    assert not any(C.SHARED_MEMORY_TARGET in a for a in last_run)


def test_main_cli_follows_run_yaml_memory_switch(tmp_path, monkeypatch):
    lab = tmp_path / "lab"
    run_dir = lab / "runs" / "r1"
    run_dir.mkdir(parents=True)
    seen = []
    monkeypatch.setattr(C.ContainerManager, "create",
                        lambda self: seen.append(self.memory_sharing) or self.name)
    C._main(["create", str(run_dir)])                 # no run.yaml -> off
    (run_dir / "run.yaml").write_text("memory_sharing: on\n")
    C._main(["create", str(run_dir)])
    (run_dir / "run.yaml").write_text("memory_sharing: 'off'\n")
    C._main(["create", str(run_dir)])
    assert seen == [False, True, False]


def test_ops_tree_is_masked_when_present(tmp_path):
    """Custom ops' source tree holds baseline.py (the yardstick); the agent only gets its
    task's staged problem files, so $LAB/ops is masked with an empty dir."""
    lab, run_dir = tmp_path / "lab", tmp_path / "lab" / "runs" / "r1"
    run_dir.mkdir(parents=True)
    argv = C.build_run_argv("n", run_dir, lab=lab, bench_repo=tmp_path / "b")
    assert not any("mask-ops" in a for a in argv)          # no ops/ -> nothing to mask
    (lab / "ops" / "Custom" / "x").mkdir(parents=True)
    argv = C.build_run_argv("n", run_dir, lab=lab, bench_repo=tmp_path / "b")
    mask = run_dir.resolve() / ".agent-home" / "mask-ops"
    spec = f"type=bind,source={mask},target={lab.resolve() / 'ops'},readonly"
    assert spec in argv and argv[argv.index(spec) - 1] == "--mount"
    assert C.agent_home_dirs(run_dir)["mask_ops"] == mask


def test_missing_recommended_skills_are_not_mounted(tmp_path):
    """The three external skills are recommended, not required: absent = not mounted."""
    lab = tmp_path / "lab"
    (lab / "skills" / "hiker-framework").mkdir(parents=True)
    (lab / "skills" / "hiker-framework" / "SKILL.md").write_text("x")
    assert C.installed_skills(lab) == ["hiker-framework"]
    assert C.installed_skills(tmp_path / "nowhere") == []



# ---- multi-accelerator hooks ----

def _argv_envs(argv):
    return [argv[i] for i in range(1, len(argv)) if argv[i - 1] == "-e"]


def test_build_run_argv_accel_hooks(tmp_path, monkeypatch):
    from hiker.gpu_runner import accel as A

    class _Rt(A.NvidiaBackend):
        name = "rtvendor"
        agent_runtime = "myrt"

    lab = tmp_path / "lab"
    run_dir = lab / "runs" / "r1"
    run_dir.mkdir(parents=True)
    bench = tmp_path / "b"
    bench.mkdir()
    monkeypatch.delenv("HIKER_AGENT_RUNTIME", raising=False)
    # NVIDIA default: no runtime override, no HIKER_ACCEL, benchmark mounts unchanged.
    argv = C.build_run_argv("n", run_dir, lab=lab, bench_repo=bench)
    assert "--runtime" not in argv and not any(a.startswith("HIKER_ACCEL=") for a in argv)
    assert f"{bench.resolve()}:/sol-execbench:ro" in argv
    # Non-NVIDIA backend: HIKER_ACCEL is injected for the in-container detector.
    monkeypatch.setattr(A, "detect", lambda refresh=False: A.AscendBackend())
    argv = C.build_run_argv("n", run_dir, lab=lab, bench_repo=bench)
    assert "HIKER_ACCEL=ascend" in _argv_envs(argv)
    # agent_runtime hook applies unless HIKER_AGENT_RUNTIME overrides it.
    monkeypatch.setattr(A, "detect", lambda refresh=False: _Rt())
    argv = C.build_run_argv("n", run_dir, lab=lab, bench_repo=bench)
    assert argv[argv.index("--runtime") + 1] == "myrt"
    assert "HIKER_ACCEL=rtvendor" in _argv_envs(argv)
    monkeypatch.setenv("HIKER_AGENT_RUNTIME", "hostrt")
    argv = C.build_run_argv("n", run_dir, lab=lab, bench_repo=bench)
    assert argv[argv.index("--runtime") + 1] == "hostrt"


@pytest.mark.parametrize("setup_rc,shim_rc,expect_execs,expect_log", [
    (0, 0, 1, False), (1, 0, 2, False), (1, 1, 2, True)])
def test_manager_create_hiker_shim_fallback(tmp_path, setup_rc, shim_rc, expect_execs,
                                            expect_log):
    fake = _FakeRun()
    mgr = _mgr(tmp_path, fake)
    (mgr.lab / "infra").mkdir(parents=True, exist_ok=True)
    (mgr.lab / C.CLAUDE_SETTINGS_SKELETON).write_text('{"theme": "dark"}')
    logs = []
    mgr._log = logs.append

    def run(argv, timeout=120):
        fake.calls.append(argv)
        rc = setup_rc if argv[:3] == ["docker", "exec", mgr.name] else (
            shim_rc if argv[:4] == ["docker", "exec", "-u", "0:0"] else 0)
        return subprocess.CompletedProcess(argv, rc, "", "patch failed")

    mgr._run = run
    mgr.create()
    # First exec runs _SETUP; a failure retries only the shim as root (-u 0:0).
    execs = [c for c in fake.calls if c[:2] == ["docker", "exec"]]
    assert len(execs) == expect_execs and "-u" not in execs[0]
    if expect_execs == 2:
        assert execs[1][:7] == ["docker", "exec", "-u", "0:0", mgr.name, "bash", "-c"]
        assert execs[1][-1] == C._HIKER_SHIM
    # A second failure is logged; a successful fallback stays quiet.
    logged = [m for m in logs if "runtime patch exited non-zero" in m]
    assert bool(logged) == expect_log
    # (the failure message carries the shim stderr)
    assert not expect_log or "patch failed" in logged[0]
