from __future__ import annotations

from hiker.flow import vcs


def _repo(tmp_path):
    r = tmp_path / "repo"
    r.mkdir()
    (r / "kernel.py").write_text("print(1)\n")
    return r


def test_init_repo_and_head(tmp_path):
    r = _repo(tmp_path)
    h = vcs.init_repo(r, msg="seed")
    assert (r / ".git").exists()
    assert len(h) == 40
    assert vcs.head(r) == h
    # idempotent
    assert vcs.init_repo(r) == h


def test_is_dirty(tmp_path):
    r = _repo(tmp_path)
    vcs.init_repo(r)
    assert not vcs.is_dirty(r)
    (r / "kernel.py").write_text("print(2)\n")
    assert vcs.is_dirty(r)


def test_tree_fingerprint_changes_with_content(tmp_path):
    r = _repo(tmp_path)
    vcs.init_repo(r)
    fp1 = vcs.tree_fingerprint(r)
    assert fp1 == vcs.tree_fingerprint(r)  # stable
    (r / "kernel.py").write_text("print(999)\n")
    assert vcs.tree_fingerprint(r) != fp1


def test_commit_all_no_change_returns_head(tmp_path):
    r = _repo(tmp_path)
    h = vcs.init_repo(r)
    assert vcs.commit_all(r, "noop") == h  # no changes -> no empty commit


def test_commit_all_with_change_and_author(tmp_path):
    r = _repo(tmp_path)
    h0 = vcs.init_repo(r)
    (r / "kernel.py").write_text("print(3)\n")
    h1 = vcs.commit_all(r, "progress", author="large_model")
    assert h1 and h1 != h0
    rc, an = vcs.git(["log", "-1", "--format=%an"], r)
    assert rc == 0 and an.strip() == "large_model"


def test_tag_and_checkout(tmp_path):
    r = _repo(tmp_path)
    vcs.init_repo(r)
    (r / "kernel.py").write_text("v1\n")
    h1 = vcs.commit_all(r, "v1")
    vcs.tag(r, "best", h1)
    (r / "kernel.py").write_text("v2\n")
    vcs.commit_all(r, "v2")
    vcs.checkout(r, h1)
    assert (r / "kernel.py").read_text() == "v1\n"


def test_commit_time(tmp_path):
    r = _repo(tmp_path)
    h = vcs.init_repo(r)
    assert "T" in vcs.commit_time(r, h)


# ---- .gitignore: profiling artifacts must stay out of snapshots (commit_all is `git add -A`) ----

def test_init_repo_writes_gitignore(tmp_path):
    r = _repo(tmp_path)
    vcs.init_repo(r)
    assert (r / ".gitignore").read_text() == vcs.DEFAULT_GITIGNORE
    rc, out = vcs.git(["ls-files"], r)
    assert rc == 0 and ".gitignore" in out.split()


def test_ensure_gitignore_does_not_clobber(tmp_path):
    r = _repo(tmp_path)
    (r / ".gitignore").write_text("mine\n")
    vcs.init_repo(r)
    assert vcs.ensure_gitignore(r) is False          # both places already set up: nothing written
    assert (r / ".gitignore").read_text() == "mine\n"  # workspace copy left untouched


def test_ensure_gitignore_writes_both_places(tmp_path):
    r = _repo(tmp_path)
    vcs.init_repo(r)
    ex = r / ".git" / "info" / "exclude"
    assert vcs.DEFAULT_GITIGNORE in (r / ".gitignore").read_text()
    assert vcs.EXCLUDE_MARKER in ex.read_text()
    # idempotent: calling again does not append a second copy
    before = ex.read_text()
    assert vcs.ensure_gitignore(r) is False
    assert ex.read_text() == before


def test_exclude_survives_agent_deleting_gitignore(tmp_path):
    """An agent "cleaning up the workspace" before finishing deletes the untracked
    .gitignore (observed in a real run). .git/info/exclude is the backstop and survives."""
    r = _repo(tmp_path)
    vcs.init_repo(r)
    (r / ".gitignore").unlink()                       # the agent deleted it in passing
    (r / "iket_out").mkdir()
    (r / "iket_out" / "big.trace.json").write_text("{}")
    (r / "kernel.py").write_text("print(2)\n")
    h = vcs.commit_all(r, "after cleanup")
    rc, out = vcs.git(["ls-tree", "-r", "--name-only", h], r)
    assert rc == 0 and "iket_out/big.trace.json" not in out.split()


def test_ensure_gitignore_writes_when_absent(tmp_path):
    r = tmp_path / "repo2"
    r.mkdir()
    assert vcs.ensure_gitignore(r) is True
    assert (r / ".gitignore").exists()


def test_commit_all_skips_profiling_artifacts(tmp_path):
    """One run-iket leaves hundreds of MB under submit/; it must never get committed,
    or the broker expands a snapshot of the same size on every `git archive`."""
    r = _repo(tmp_path)
    vcs.init_repo(r)
    (r / "iket_out").mkdir()
    (r / "iket_out" / "iket_pid_0x90.trace.json").write_text("{}")
    (r / "iket_out" / "iket_pid_0x90.pftrace").write_text("binary")
    (r / "iket_out_split").mkdir()
    (r / "iket_out_split" / "iket_pid_0x90.pftrace.gz").write_text("gz")
    (r / "__pycache__").mkdir()
    (r / "__pycache__" / "kernel.cpython-312.pyc").write_text("pyc")
    (r / "report.ncu-rep").write_text("ncu")
    (r / "probe.py").write_text("print('probe')\n")      # small text: committed as usual
    (r / "kernel.py").write_text("print(2)\n")

    h = vcs.commit_all(r, "progress")
    rc, out = vcs.git(["ls-tree", "-r", "--name-only", h], r)
    assert rc == 0
    assert set(out.split()) == {".gitignore", "kernel.py", "probe.py"}


def test_git_error_on_non_repo(tmp_path):
    rc, _ = vcs.git(["rev-parse", "HEAD"], tmp_path)
    assert rc != 0
    assert vcs.head(tmp_path) is None


def test_git_missing_binary(tmp_path, monkeypatch):
    def boom(*a, **k):
        raise OSError("no git")
    monkeypatch.setattr(vcs.subprocess, "run", boom)
    rc, _ = vcs.git(["status"], tmp_path)
    assert rc == 127


def test_tree_fingerprint_ignores_pycache(tmp_path):
    """A .pyc is derived, never a deliverable, and CPython rewrites it on import. While
    __pycache__ counted, every round that merely imported kernel.py looked productive,
    so "did this round change anything" degenerated into "did python run" -- idle rounds
    were scored OK and stall detection (predict_then_calibrate) could never trigger."""
    r = _repo(tmp_path)
    vcs.init_repo(r)
    fp = vcs.tree_fingerprint(r)
    cache = r / "__pycache__"
    cache.mkdir()
    (cache / "kernel.cpython-312.pyc").write_bytes(b"\x00compiled")
    assert vcs.tree_fingerprint(r) == fp
    (cache / "kernel.cpython-312.pyc").write_bytes(b"\x00recompiled-differently")
    assert vcs.tree_fingerprint(r) == fp
    # a nested one (e.g. a helper package the agent wrote) is skipped too
    nested = r / "pkg" / "__pycache__"
    nested.mkdir(parents=True)
    (nested / "m.pyc").write_bytes(b"x")
    assert vcs.tree_fingerprint(r) == fp
    # real source edits are still seen
    (r / "kernel.py").write_text("print(999)\n")
    assert vcs.tree_fingerprint(r) != fp
