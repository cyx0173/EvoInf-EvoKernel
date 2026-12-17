"""git wrappers (DESIGN §4.3 / §6.1).

The unit of submission is one git commit, so git has to be reliable. When two
agents commit concurrently under live_weave, git's own `.git/index.lock` makes the
second one **fail hard** (not "contamination" -- a crash). The handling here is
**backoff-and-retry, not locking** -- agents still coordinate zero; the one that
loses the lock race just waits and tries again, naturally picking up whatever the
other one has already written to disk.
"""

from __future__ import annotations

import hashlib
import pathlib
import random
import subprocess
import time
from typing import List, Optional, Tuple

LOCK_HINTS = ("index.lock", "Unable to create", "another git process")

# Default .gitignore for the submit repo. **Required**, because the submit path is
# `git add -A` (commit_all), and the broker expands the whole tree of every commit
# with `git archive | tar -x` for evaluation (`submit/broker.py:_checkout_snapshot`).
# Once an agent has profiled inside the workspace, not ignoring means committing the
# profiling artifacts too: one observed `run-iket --postprocess all` left 461MB under
# submit/ (`iket_pid_0x90.trace.json` 310MB + `.pftrace` 134MB), and a run's submission
# quota is 100 -- every submission expands another snapshot of the same size, and the
# host disk dies first.
# Only **machine-generated profiling artifacts and caches** are blocked; small text
# files such as probe scripts are still committed as usual (they are a useful record).
DEFAULT_GITIGNORE = """\
# Written automatically by hiker (vcs.DEFAULT_GITIGNORE). The unit of submission is a
# git commit and evaluation runs on the whole `git archive` tree -- profiling artifacts
# are often hundreds of MB; keep them out of snapshots.
__pycache__/
*.py[cod]
iket_out*/
*.pftrace
*.pftrace.gz
*.trace.json
*.ncu-rep
*.nsys-rep
*.sqlite
"""

# Dedup marker for our block in `.git/info/exclude` (ensure_gitignore relies on it for idempotency).
EXCLUDE_MARKER = "# --- hiker: profiling artifacts stay out of snapshots (agent-proof copy) ---"


def git(args: List[str], cwd: pathlib.Path, *,
        retries: int = 6, timeout: int = 120) -> Tuple[int, str]:
    last = (1, "")
    for i in range(retries):
        try:
            p = subprocess.run(
                ["git", *args], cwd=str(cwd), capture_output=True, text=True, timeout=timeout
            )
        except (OSError, subprocess.SubprocessError) as e:
            last = (127, str(e))
            break
        out = (p.stdout or "") + (p.stderr or "")
        if p.returncode == 0 or not any(h in out for h in LOCK_HINTS):
            return p.returncode, out.strip()
        last = (p.returncode, out.strip())
        time.sleep(random.uniform(0.05, 0.3) * (i + 1))  # hit index.lock: back off and retry
    return last


def init_repo(repo: pathlib.Path, *, msg: str = "seed") -> str:
    repo = pathlib.Path(repo)
    if not (repo / ".git").exists():
        git(["init", "-q"], repo)
        git(["config", "user.email", "hiker@hiker.local"], repo)
        git(["config", "user.name", "hiker"], repo)
        git(["config", "gc.auto", "0"], repo)
    ensure_gitignore(repo)
    if head(repo) is None:
        git(["add", "-A"], repo)
        git(["commit", "-q", "-m", msg, "--allow-empty"], repo)
    return head(repo) or ""


def ensure_gitignore(repo: pathlib.Path) -> bool:
    """Install ignore rules in the submit repo. Returns whether anything was actually written.

    **Belt and braces -- write both places**:

    - The workspace `.gitignore` -- the one the agent sees; if it already exists it is
      left untouched (rules the agent added are its own call).
    - `.git/info/exclude` -- the real backstop. Observed: an evo architect "cleaned up
      the workspace" before finishing and deleted the **untracked** `.gitignore`
      together with `iket_out/` / `probe.py`, and the rules stopped working on the spot.
      The copy under `.git/` is neither visible to nor (casually) deletable by the
      agent, and it is not in the workspace -- so it does not affect the
      `tree_fingerprint` idle detection.

    Idempotent: dedup via `EXCLUDE_MARKER`, so repeated calls do not append the rules twice.
    """
    repo = pathlib.Path(repo)
    wrote = False

    p = repo / ".gitignore"
    if not p.exists():
        p.write_text(DEFAULT_GITIGNORE)
        wrote = True

    info = repo / ".git" / "info"
    if info.parent.is_dir():                       # skip when .git is a file (worktree)
        info.mkdir(parents=True, exist_ok=True)
        ex = info / "exclude"
        cur = ex.read_text() if ex.exists() else ""
        if EXCLUDE_MARKER not in cur:
            sep = "" if (not cur or cur.endswith("\n")) else "\n"
            ex.write_text(f"{cur}{sep}{EXCLUDE_MARKER}\n{DEFAULT_GITIGNORE}")
            wrote = True

    return wrote


def head(repo: pathlib.Path) -> Optional[str]:
    rc, out = git(["rev-parse", "HEAD"], repo)
    return out.strip() if rc == 0 else None


def is_dirty(repo: pathlib.Path) -> bool:
    rc, out = git(["status", "--porcelain"], repo)
    return bool(out.strip()) if rc == 0 else False


def tree_fingerprint(repo: pathlib.Path) -> str:
    """Hash of HEAD + workspace contents. Used only by the flow to decide "did this
    round touch anything"; **not an acceptance criterion** -- the gate looks only at
    official scores (DESIGN §4.4).

    Hashes file contents directly instead of using `git status --porcelain`:
    porcelain only reports *which files* changed, so two consecutive rounds that both
    edit the same already-dirty file produce identical output and would be misjudged
    as idle. Also deliberately avoids touching the index (`git add`/`write-tree`) so
    as not to fight live_weave's concurrent commits for the lock.

    **`__pycache__` is excluded.** A `.pyc` is derived, never a deliverable, and
    CPython rewrites it whenever the source is newer -- so merely importing
    `kernel.py` (which every selftest and every local check does) changed the
    fingerprint and made the round look productive. That turned "did this round touch
    anything" into "did this round run python at all": idle rounds were scored OK, and
    anything built on the signal silently stopped working -- `predict_then_calibrate`
    counts consecutive non-changing rounds to decide when the advisor gets to play, so
    its stall counter could never reach the trigger and the second model never ran.
    """
    h = hashlib.sha256()
    h.update((head(repo) or "").encode())
    root = pathlib.Path(repo)
    for p in sorted(root.rglob("*")):
        if ".git" in p.parts or "__pycache__" in p.parts or not p.is_file():
            continue
        try:
            st = p.stat()
            h.update(str(p.relative_to(root)).encode())
            h.update(str(st.st_size).encode())
            h.update(p.read_bytes() if st.st_size <= 4 << 20 else str(st.st_mtime_ns).encode())
        except OSError:
            continue  # file half-written by a concurrent writer: skip; the next round will see it
    return h.hexdigest()


def commit_all(repo: pathlib.Path, msg: str, *, author: Optional[str] = None) -> Optional[str]:
    """Commit all changes. With no changes, return the current HEAD (no empty commit)."""
    repo = pathlib.Path(repo)
    git(["add", "-A"], repo)
    rc, _ = git(["diff", "--cached", "--quiet"], repo)
    if rc == 0:
        return head(repo)  # no changes
    args = ["commit", "-q", "-m", msg]
    if author:
        args += ["--author", f"{author} <{author}@hiker.local>"]
    rc, _ = git(args, repo)
    if rc != 0:
        return None
    return head(repo)


def tag(repo: pathlib.Path, name: str, commit: Optional[str] = None) -> None:
    git(["tag", "-f", name] + ([commit] if commit else []), repo)


def checkout(repo: pathlib.Path, commit: str) -> Tuple[int, str]:
    git(["stash", "push", "-u", "-m", "hiker-auto"], repo)
    return git(["checkout", "-f", commit, "--", "."], repo)


def commit_time(repo: pathlib.Path, commit: str) -> str:
    rc, out = git(["show", "-s", "--format=%cI", commit], repo)
    return out.strip() if rc == 0 else ""


def log_oneline(repo: pathlib.Path, n: int = 10) -> str:
    rc, out = git(["log", f"-{n}", "--oneline"], repo)
    return out if rc == 0 else ""
