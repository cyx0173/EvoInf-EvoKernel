"""gpu_runner mount policy (pure path logic; never touches docker/GPU/socket).

Why this file exists: across several concurrent runs, 14 of 17 `hiker selftest` calls were
judged out of bounds by the daemon (`extra_mount is not under an allowed root: .../bench_repo/
data/benchmark/L1`), rc=126, while **official evaluation was all green** (host-side
evaluation does not go through the daemon's checks), so nothing looked wrong in
summary/ledger -- the agent just never got any selftest results. Root cause: the benchmark
root in `runner` was hardcoded as `$HIKER_WORKSPACE/SOL-ExecBench` and missed the move of the
benchmark into the `bench_repo/` submodule. This had zero tests; the three invariants below
pin it down.

Also pinned: "an exec container only sees this task's directory". Previously the whole
--allow root (all of runs/) was mounted rw into every exec container, and gpu-run could in
practice write into other runs.
"""

from __future__ import annotations

import pytest

from hiker.gpu_runner import daemon as D, runner as R


@pytest.fixture()
def fake_tree(tmp_path, monkeypatch):
    """A fake repo: repo_root/bench_repo is the benchmark tree, repo_root/runs the job root."""
    (tmp_path / "bench_repo" / "data" / "benchmark" / "L1").mkdir(parents=True)
    (tmp_path / "runs").mkdir()
    monkeypatch.setenv("HIKER_ROOT", str(tmp_path))          # util.repo_root()
    monkeypatch.delenv("HIKER_BENCH_REPO", raising=False)
    monkeypatch.delenv("HIKER_BENCH_SRC", raising=False)
    return tmp_path


def _task(root, run="r1", name="t"):
    td = root / "runs" / run / "tasks" / name
    (td / "task").mkdir(parents=True)
    (td / "task" / "manifest.json").write_text("{}")
    (td / "submit").mkdir()
    return td


def _mounts(args):
    return [args[i + 1] for i, a in enumerate(args) if a == "-v"]


def test_bench_src_follows_submodule(fake_tree):
    """Benchmark root defaults to util.bench_repo() = <repo root>/bench_repo, not the old tree."""
    assert R.bench_src() == (fake_tree / "bench_repo").resolve()


def test_bench_src_env_override(fake_tree, monkeypatch):
    other = fake_tree / "elsewhere"
    other.mkdir()
    monkeypatch.setenv("HIKER_BENCH_SRC", str(other))
    assert R.bench_src() == other.resolve()


def test_build_docker_cmd_mounts_same_tree_as_fixed_roots(fake_tree):
    """The tree mounted at `/sol-execbench` must be the same one fixed_roots validates against.

    Each place used to have its own default: changing only one makes "the mounted tree" !=
    "the validation tree", and that mismatch shows up in detail.csv only as a single FAILED row.
    """
    args = R.build_docker_cmd(["true"], gpu=0, cwd=fake_tree / "runs", env={})
    bench = R.bench_src()
    assert f"{bench}:/sol-execbench:ro" in args
    assert (bench, True) == R.fixed_roots()[0]


def test_check_mount_accepts_bench_subdir(fake_tree, monkeypatch):
    """A benchmark subdirectory -> None (already mounted ro by the fixed policy), **not** an error.

    This is the regression point of that bug: the evaluator's extra_mounts include
    `bench_repo/data/benchmark/<category>`, which used to be rejected here -> selftest rc=126.
    """
    monkeypatch.setattr(D, "_ALLOW_ROOTS", [(fake_tree / "runs").resolve()])
    scope = _task(fake_tree).resolve()
    assert D._check_mount(str(fake_tree / "bench_repo" / "data" / "benchmark" / "L1"),
                          scope) is None


def test_check_mount_confined_to_task_scope(fake_tree, monkeypatch):
    monkeypatch.setattr(D, "_ALLOW_ROOTS", [(fake_tree / "runs").resolve()])
    scope = _task(fake_tree).resolve()
    _task(fake_tree, name="other")
    _task(fake_tree, run="r2")
    inside = scope / "evals"
    assert D._check_mount(str(inside), scope) == inside.resolve()
    # Another task in the same run, another run: both under --allow but outside this task's
    # directory -> rejected
    for bad in (fake_tree / "runs" / "r1" / "tasks" / "other",
                fake_tree / "runs" / "r2" / "tasks" / "t", fake_tree / "runs"):
        with pytest.raises(PermissionError, match="this task's directory"):
            D._check_mount(str(bad), scope)
    with pytest.raises(PermissionError, match="allowed root"):
        D._check_mount(str(fake_tree / "somewhere-else"), scope)


def test_task_scope_is_outermost_task_dir(fake_tree):
    td = _task(fake_tree).resolve()
    assert R.task_scope(td / "submit") == td
    assert R.task_scope(td) == td
    # The pre-submit snapshot carries its own task/manifest.json; the scope is still the outer
    # task directory, otherwise outputs written to tasks/<task>/evals/selftest-* can't be mounted
    snap = td / "evals" / ".presnap-abc-1"
    (snap / "task").mkdir(parents=True)
    (snap / "task" / "manifest.json").write_text("{}")
    assert R.task_scope(snap) == td
    # Not under any task directory: the scope is cwd itself
    adhoc = fake_tree / "runs" / "_debug"
    adhoc.mkdir()
    assert R.task_scope(adhoc) == adhoc.resolve()


def test_exec_mounts_only_bench_and_task_dir(fake_tree):
    """No whole runs/ tree, no other tasks, no shared stage / cache roots."""
    td = _task(fake_tree).resolve()
    _task(fake_tree, name="other")
    for purpose in R.PURPOSES:
        args = R.build_docker_cmd(["true"], gpu=0, cwd=td / "submit", env={},
                                  extra_mounts=[td / "evals"], purpose=purpose)
        bench = R.bench_src()
        assert sorted(_mounts(args)) == sorted([f"{bench}:/sol-execbench:ro",
                                                f"{bench}:{bench}:ro", f"{td}:{td}"])
        assert f"SOLEXECBENCH_CACHE_PATH={R.CONTAINER_CACHE}" in args


def test_eval_and_dev_privileges(fake_tree):
    """eval: host uid, no caps, offline. dev: root+SYS_ADMIN, private IPC, and an entrypoint
    that skips clock locking."""
    td = _task(fake_tree).resolve()
    ev = R.build_docker_cmd(["sol-execbench", "x"], gpu=3, cwd=td, env={},
                            purpose=R.PURPOSE_EVAL)
    assert "--network" in ev and ev[ev.index("--network") + 1] == "none"
    assert "--ipc=host" in ev
    for bad in ("--user", "--cap-add", "--entrypoint", "--privileged"):
        assert bad not in ev
    assert ev[-3:] == [R.DEFAULT_EVAL_IMAGE, "sol-execbench", "x"]

    dv = R.build_docker_cmd(["ncu", "python", "k.py"], gpu=3, cwd=td, env={},
                            purpose=R.PURPOSE_DEV)
    assert dv[dv.index("--user") + 1] == "0:0"
    assert dv[dv.index("--cap-add") + 1] == "SYS_ADMIN"
    assert dv[dv.index("--entrypoint") + 1] == "/bin/bash"
    assert "--ipc=host" not in dv and "--privileged" not in dv
    assert dv[dv.index("--network") + 1] == "none"  # dev is offline too (most privileged)
    i = dv.index(R.DEFAULT_AGENT_IMAGE)
    assert dv[i + 1:] == ["-c", R.DEV_WRAPPER, "hiker-dev", "ncu", "python", "k.py"]


def test_dev_chown_targets_rw_mounts(fake_tree, monkeypatch):
    td = _task(fake_tree).resolve()
    monkeypatch.setattr(R.os, "getuid", lambda: 1001)
    monkeypatch.setattr(R.os, "getgid", lambda: 1002)
    dv = R.build_docker_cmd(["true"], gpu=0, cwd=td, env={}, purpose=R.PURPOSE_DEV)
    assert "HIKER_CHOWN=1001:1002" in dv and f"HIKER_CHOWN_PATHS={td}" in dv
    # Clients cannot inject these two variables (not in ENV_ALLOW)
    assert "HIKER_CHOWN" not in R.ENV_ALLOW and "HIKER_CHOWN_PATHS" not in R.ENV_ALLOW
    # Host itself is root: no chown needed
    monkeypatch.setattr(R.os, "getuid", lambda: 0)
    dv = R.build_docker_cmd(["true"], gpu=0, cwd=td, env={}, purpose=R.PURPOSE_DEV)
    assert not any(a.startswith("HIKER_CHOWN") for a in dv)


def _wrap(*cmd, timeout=10):
    import subprocess
    return subprocess.run(["bash", "-c", R.DEV_WRAPPER, "hiker-dev", *cmd],
                          capture_output=True, text=True, timeout=timeout)


def test_dev_wrapper_passes_rc_and_output():
    r = _wrap("bash", "-c", "echo hi; exit 7")
    assert r.returncode == 7 and r.stdout == "hi\n"
    assert _wrap("true").returncode == 0


def test_dev_wrapper_forwards_term_and_waits(tmp_path):
    """Timeouts use `docker stop` (TERM): the wrapper must forward TERM and wait before cleanup."""
    import signal
    import subprocess
    import time
    flag = tmp_path / "got-term"
    child = f"trap 'touch {flag}; exit 5' TERM; sleep 30 & wait"
    p = subprocess.Popen(["bash", "-c", R.DEV_WRAPPER, "hiker-dev", "bash", "-c", child])
    time.sleep(0.5)
    p.send_signal(signal.SIGTERM)
    assert p.wait(timeout=10) == 5 and flag.exists()



# ---- multi-accelerator hooks in the runner ----

def test_runner_backend_dev_caps(monkeypatch):
    from hiker.gpu_runner import accel as A

    class _Other(A.NvidiaBackend):
        name = "other"
        dev_caps = ("--cap-add", "OTHER_CAP")

    # dev_caps are injected into dev containers only.
    dev = R._purpose_args(R.PURPOSE_DEV, [])
    assert dev[dev.index("--cap-add") + 1] == "SYS_ADMIN"
    monkeypatch.setattr(A, "detect", lambda refresh=False: _Other())
    dev = R._purpose_args(R.PURPOSE_DEV, [])
    assert dev[dev.index("--cap-add") + 1] == "OTHER_CAP" and "SYS_ADMIN" not in dev
    assert "--cap-add" not in R._purpose_args(R.PURPOSE_EVAL, [])


def test_runner_scrubs_visible_device_envs(fake_tree):
    # build_docker_cmd clears other vendors' leftovers before applying the active backend's.
    env = {"CUDA_VISIBLE_DEVICES": "9", "ASCEND_RT_VISIBLE_DEVICES": "7",
           "HIP_VISIBLE_DEVICES": "6", "MUSA_VISIBLE_DEVICES": "5", "OMP_NUM_THREADS": "4"}
    args = R.build_docker_cmd(["true"], gpu=2, cwd=fake_tree / "runs", env=env)
    vals = [args[i + 1] for i, a in enumerate(args) if a == "-e"]
    assert vals.count("CUDA_VISIBLE_DEVICES=0") == 1
    assert "OMP_NUM_THREADS=4" in vals
    assert not any(v.startswith(("CUDA_VISIBLE_DEVICES=9", "ASCEND_RT_VISIBLE_DEVICES=",
                                "HIP_VISIBLE_DEVICES=", "MUSA_VISIBLE_DEVICES=")) for v in vals)
