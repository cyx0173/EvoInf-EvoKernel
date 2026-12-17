"""plan_bestof_merge -- 1 main agent plans linearly; at each step x subagents
compete in parallel in git worktrees (best-of-x); only the main agent does the
careful merge.

Scheduling shape:

    plan(main) -> [ step_k: checkpoint -> fork x worktrees
                    -> x subs each write a version **in parallel** (no selftest/submit)
                    -> main reads all candidates and merges carefully (may take only part of one)
                    -> selftest / submit -> overwrite STEP.md for the next step ] x N -> DONE

The task as a whole advances linearly; each step just has a best-of-x
competition inside it. The right to merge and to submit belongs **only to main**.

Hard configuration requirements (conclusion of the flow-critic pre-merge review):

* **run.yaml must set `max_round_secs` explicitly.** With the default (half the
  total budget), the plan + sub turns eat the whole budget and the merge turn
  (**the only submission channel**) starves -> zero submissions for the whole
  run -> the gate rules DEAD and bumps the circuit-breaker count. Each step of
  this flow needs at least three turns: plan/sub/merge.
* **`min_step_secs` should be >= 2x`max_round_secs` + margin** (suggested 2700
  vs 1200): it only decides "whether to open a new step"; it does not shrink
  the sub turn's timeout. Set it too small and the last step's subs use up
  their cap, merge gets only scraps, and once it is KILLed nobody merges and
  nobody writes STEP/DONE.

Key design points (why it is written this way; think before changing):

* **Role convention**: the agent named `large_model` is main (planner/merger);
  all others are subagents (x = number of other agents). Fallback when the name
  is missing: the last one = main, the rest = subs. With only one agent it
  degenerates to x=1 self best-of-1 (for smoke tests).
* **The fork point must be a commit**: before each step `vcs.commit_all` makes
  a checkpoint -- the merge round may have changed the working tree without
  submitting (e.g. it did not beat the historical best and did not want to
  spend quota), and `git worktree add` only knows HEAD; without the checkpoint
  the previous step's merge result would vanish from the fork point. commit_all
  makes no empty commit when nothing changed; checkpoints do not consume submit
  quota (quota only counts ledger rows).
* **Worktrees live under the task dir, outside the submit dir**
  (`tasks/<task>/worktrees/`): not part of `tree_fingerprint` (idle detection
  only looks at the main working tree), not part of the `git add -A` snapshot;
  host and container paths are isomorphic (container.py), so the absolute path
  pointers inside `.git` resolve on both sides.
* **Sub rounds must not selftest/submit**: the evaluator hard-codes evaluating
  `task_dir/submit` (`_bench_cmd`), so a selftest from a sub's worktree
  evaluates the main working tree -- the signal is wrong; submit is worse, it
  would submit main's half-finished work and burn quota (`find_task_dir` walking
  up from the worktree finds the task dir just the same, so the red line can
  only be enforced by the prompt + after-the-fact detection). A sub's only GPU
  signal is a self-built microbenchmark via `hiker gpu-run`.
* **cwd is still the main working tree**: `TaskHandle.round()` fixes
  `cwd=submit_dir` (shared-layer boundary, not bypassed); subs cd over using
  the absolute worktree path on the first line of the prompt. A sub round's
  `res.changed` is therefore a **line-crossing signal** (a well-behaved sub never
  touches the main working tree); when the flow detects it, it warns and puts
  the warning into the merge prompt for main to check. Attribution is limited:
  under concurrency the fingerprint is global to the working tree, so one
  offender makes the whole group changed=True.
* **Convergence criteria**:
  - main explicitly runs `echo reason > state/DONE` -> `converged` (the gate
    seals the task as final when the score is tied, so this declaration is
    reserved for an explicit statement by main).
  - `max_idle` consecutive merge rounds with "zero progress" -> `stalled` (**not**
    converged: for a tie without converged the gate goes RETRY and does not seal
    -- "reject everything and try a new idea" is a normal research move and
    must not be translated into "this task is done"). "Progress" = the main
    working tree fingerprint changed **or** the content of the four files under
    state/ (STATE/PLAN/STEP/JOURNAL) changed (main's required outputs all live
    under state/, outside the submit fingerprint; looking only at res.changed
    would record serious re-planning as idle).
  - **All** subs in a step apifail -> the step has no candidates; skip the merge
    round (don't burn main's turn merging thin air) and don't count it as a
    stall; two such steps in a row -> `infra_failure`.
* **Staggered sub start** (`sub_stagger_secs`, default 2s): ScriptDriver writes
  the prompt to the task-level shared `logs/last_prompt.txt`, so concurrent
  builds overwrite each other (real-model drivers don't have this problem); a
  few seconds of stagger makes smoke tests reliable and also avoids API bursts
  in real runs.
* **Observability**: at the end of each step a structured one-line summary is
  written to flow.log
  (`step=N sub=<name>:<kind>:<secs>s:patch=<bytes>B ... merge=<kind> changed=<bool>`);
  it is how "who produced what" in best-of-x is reconstructed -- in the
  standard outputs subs always have rounds_ok=0 and the agent column of
  submissions.csv is always main, so sub contributions cannot be counted there.

Each candidate's full patch is archived at `worktrees/archive/stepNN-<sub>.patch`
(the worktree itself is deleted after the merge round, so profiling artifacts
don't pile up on disk); which sub was adopted is in JOURNAL.md and that directory.
"""

import shutil
import threading
import time

from hiker import util
from hiker.flow import Flow, TaskHandle, vcs

STATE_INIT = """# STATE -- main's cross-round memory

<!-- Only main writes this. Update at the end of each round: task assessment,
     current implementation, best result, disproven directions. -->

## Task assessment (bottleneck type / baseline data)
(not started)

## Current implementation
(not started)

## Best result
(none yet)

## Disproven / dead ends (with reasons)
(none)
"""

JOURNAL_INIT = """# JOURNAL -- per-step log

<!-- main appends in every merge round: ### Step N -- what was adopted from whom (UTC) --
     a one-line review of each candidate, the merge decision and its rationale,
     selftest/submit results. -->
"""

FALLBACK_BRIEF = ("(main has not written STEP.md yet. Read PLAN.md and the task spec, "
                  "decide for yourself the most valuable step right now, and state in "
                  "NOTES.md which goal you worked toward.)")

# State files holding main's required outputs: besides the main working tree
# fingerprint, the merge round's "progress" check also looks at these (all under
# state/, not part of tree_fingerprint)
STATE_FILES = ("STATE.md", "PLAN.md", "STEP.md", "JOURNAL.md")


class PlanBestofMerge(Flow):
    name = "plan_bestof_merge"

    # ---- roles ----
    def _roles(self, task: TaskHandle):
        by_name = {a.name: a for a in task.agents}
        main = by_name.get("large_model") or task.agents[-1]
        subs = [a for a in task.agents if a is not main]
        return main, (subs or [main])

    def _state_snapshot(self, task: TaskHandle) -> str:
        return "\0".join(task.read_state(n) for n in STATE_FILES)

    # ---- worktree management (all via vcs.git, which has index.lock backoff built in) ----
    def _wt_root(self, task: TaskHandle):
        return task.dir / "worktrees"

    def _remove_worktree(self, task: TaskHandle, wt) -> None:
        vcs.git(["worktree", "remove", "--force", str(wt)], task.submit_dir)
        shutil.rmtree(wt, ignore_errors=True)

    def _cleanup_worktrees(self, task: TaskHandle) -> None:
        """Remove worktrees left behind by a crashed previous attempt (the archive is kept)."""
        root = self._wt_root(task)
        if root.is_dir():
            for p in root.iterdir():
                if p.is_dir() and p.name != "archive":
                    self._remove_worktree(task, p)
        vcs.git(["worktree", "prune"], task.submit_dir)

    def _add_worktree(self, task: TaskHandle, wt) -> bool:
        self._remove_worktree(task, wt)
        vcs.git(["worktree", "prune"], task.submit_dir)
        rc, out = vcs.git(["worktree", "add", "--detach", str(wt), "HEAD"],
                          task.submit_dir)
        if rc != 0:
            task.log(f"worktree add failed {wt.name}: {out[:200]}")
        return rc == 0

    def _archive_worktree(self, task: TaskHandle, step: int, sub_name: str, wt):
        """Save the candidate's changes as a patch (the worktree itself is deleted afterwards).

        Returns (diffstat summary, patch byte count). `add -A` makes the diff
        cover new files -- a worktree has its own index, so staging there does
        not affect the main working tree; profiling artifacts are blocked by
        `.git/info/exclude` (shared with the main repo). A git failure (timeout
        etc.) would turn a real candidate into an empty patch, so rc!=0 must be
        logged, lest it mislead the merge decision.
        """
        rc_a, out_a = vcs.git(["add", "-A"], wt)
        rc_s, stat = vcs.git(["diff", "--cached", "--stat", "HEAD"], wt)
        rc_p, patch = vcs.git(["diff", "--cached", "HEAD"], wt)
        if rc_a or rc_s or rc_p:
            task.log(f"⚠️ archive {wt.name} git failed rc={rc_a}/{rc_s}/{rc_p} "
                     f"{(out_a or stat or patch)[:150]}")
        if rc_p != 0:
            patch = ""
        adir = self._wt_root(task) / "archive"
        adir.mkdir(parents=True, exist_ok=True)
        (adir / f"step{step:02d}-{sub_name}.patch").write_text(patch)
        stat = ("\n".join(stat.strip().splitlines()[-12:]) if rc_s == 0
                else "(diff failed, see flow.log)")
        return (stat or "(no changes)"), len(patch.encode())

    # ---- main loop ----
    def run(self, task: TaskHandle) -> None:
        task.ensure_state("STATE.md", STATE_INIT)
        task.ensure_state("JOURNAL.md", JOURNAL_INIT)
        main, subs = self._roles(task)
        max_steps = int(self.cfg.get("max_steps", 8))
        max_infra = int(self.cfg.get("max_infra_streak", 5))
        stagger = float(self.cfg.get("sub_stagger_secs", 2.0))
        # Opening a new step needs at least "one sub turn + one merge turn"; it does
        # not shrink the sub turn's timeout, so it must be >= 2x max_round_secs + margin
        # (see the module docstring)
        step_reserve = max(2 * self.min_round_secs,
                           float(self.cfg.get("min_step_secs", 600)))
        task.log(f"plan_bestof_merge: main={main.name}({main.driver.model}) "
                 f"x={len(subs)} subs={[a.name for a in subs]} "
                 f"max_steps={max_steps} step_reserve={int(step_reserve)}s")
        self._cleanup_worktrees(task)
        # state/ persists across attempts: a DONE left by the previous attempt would make this one
        # converge instantly, so archive it
        done = task.state_file("DONE")
        if done.exists():
            done.rename(task.state_dir / f"DONE.attempt-{int(time.time())}")
            task.log("found DONE from previous attempt, archived it, starting over")

        # ---- phase 1: planning (retry if STEP.md is not written;
        #      at most 1+plan_retries times within budget) ----
        for attempt in range(1 + int(self.cfg.get("plan_retries", 2))):
            if task.budget.remaining <= self.min_round_secs:
                break
            prompt = task.render("plan.md", AGENT_NAME=main.name,
                                 AGENT_MODEL=main.driver.model,
                                 X=len(subs), MAX_STEPS=max_steps,
                                 ROUND_HUMAN=util.human_secs(self.round_timeout(task)))
            task.round(main, prompt, timeout=self.round_timeout(task),
                       label=f"plan attempt={attempt + 1}")
            if task.read_state("STEP.md").strip():
                break
            task.log(f"STEP.md still empty after plan round (attempt={attempt + 1})")

        # ---- phase 2: linear steps, best-of-x per step ----
        merge_idle = 0       # consecutive "zero progress" merge rounds
        infra_steps = 0      # consecutive "all subs apifail" steps
        step = 0
        while task.budget.remaining > step_reserve and step < max_steps:
            if task.state_file("DONE").exists():
                task.log(f"DONE: {task.read_state('DONE')[:200]}")
                return task.finish("converged")
            step += 1

            # fork-point checkpoint: commit any uncommitted changes the merge round
            # may have left into HEAD
            vcs.commit_all(task.submit_dir, f"flow: step {step} fork point")
            pairs = []
            for sub in subs:
                wt = self._wt_root(task) / f"step{step:02d}-{sub.name}"
                if self._add_worktree(task, wt):
                    pairs.append((sub, wt))
            if not pairs:
                task.log("could not create any worktree, stopping")
                return task.finish("infra_failure")

            step_brief = task.read_state("STEP.md").strip() or FALLBACK_BRIEF
            plan_text = task.read_state("PLAN.md").strip() or "(no PLAN.md yet)"
            sub_results = {}

            def _sub_round(sub, wt, *, step=step, pairs=pairs, sub_results=sub_results,
                           step_brief=step_brief, plan_text=plan_text):
                try:
                    prompt = task.render(
                        "step.md", STEP=step, AGENT_NAME=sub.name,
                        AGENT_MODEL=sub.driver.model, WORKTREE=str(wt),
                        X=len(pairs), STEP_BRIEF=step_brief, PLAN=plan_text,
                        ROUND_HUMAN=util.human_secs(self.round_timeout(task)),
                        PEERS=", ".join(s.name for s, _ in pairs if s is not sub) or "(none)",
                    )
                    sub_results[sub.name] = task.round(
                        sub, prompt, timeout=self.round_timeout(task),
                        label=f"step={step} sub={sub.name}")
                # an uncaught raise in a thread = the sub silently vanishes; must log it
                except Exception as e:
                    task.log(f"⚠️ step {step} sub={sub.name} thread exception: {e!r}")

            threads = []
            for sub, wt in pairs:
                th = threading.Thread(target=_sub_round, args=(sub, wt),
                                      name=f"bestof-{sub.name}", daemon=True)
                th.start()
                threads.append(th)
                if stagger > 0:
                    time.sleep(stagger)
            for th in threads:
                th.join()

            # sub line-crossing check: sub rounds must not touch the main working tree
            # (limited attribution: one offender makes the whole group changed)
            tainted = [n for n, r in sub_results.items() if r.changed]
            if tainted:
                task.log(f"⚠️ step {step} main working tree modified during sub phase "
                         f"(suspects: {tainted}), red line crossed, "
                         f"warning attached to merge prompt")

            lines = []
            summary = []
            any_candidate = False
            for sub, wt in pairs:
                stat, nbytes = self._archive_worktree(task, step, sub.name, wt)
                any_candidate = any_candidate or nbytes > 0
                notes = "has NOTES.md" if (wt / "NOTES.md").exists() else "⚠️ no NOTES.md written"
                lines.append(f"### Candidate {sub.name} ({notes})\nPath: {wt}\n"
                             f"diffstat (relative to this step's starting point):\n{stat}\n")
                r = sub_results.get(sub.name)
                summary.append(f"{sub.name}:{r.kind if r else 'crashed'}:"
                               f"{int(r.duration_s) if r else 0}s:patch={nbytes}B")

            all_apifail = not sub_results or all(
                r.kind == "apifail" for r in sub_results.values()
            )
            if not any_candidate and all_apifail:
                # The whole step was wiped out (relay outage etc.): no candidates; don't burn
                # main's turn merging thin air, and don't count it as a stall; STEP.md is
                # kept as is, so the next step automatically retries the same step
                infra_steps += 1
                for _, wt in pairs:
                    self._remove_worktree(task, wt)
                vcs.git(["worktree", "prune"], task.submit_dir)
                task.log(f"step summary: step={step} {' '.join(summary)} "
                         f"merge=skipped(all subs failed, consecutive {infra_steps})")
                if infra_steps >= 2:
                    return task.finish("infra_failure")
                continue
            infra_steps = 0

            taint_warn = ""
            if tainted:
                taint_warn = (f"\n⚠️ **Warning**: the main working tree was modified during "
                              f"the sub phase (red line violated, suspects: "
                              f"{', '.join(tainted)}). Before merging, check the main working "
                              f"tree with `git status` + `git diff`, and revert any change "
                              f"you cannot account for.\n")
            state_before = self._state_snapshot(task)
            mprompt = task.render(
                "merge.md", STEP=step, AGENT_NAME=main.name,
                AGENT_MODEL=main.driver.model, X=len(pairs),
                CANDIDATES=taint_warn + "\n".join(lines),
                ARCHIVE_DIR=str(self._wt_root(task) / "archive"),
                MAX_IDLE=self.max_idle,
                ROUND_HUMAN=util.human_secs(self.round_timeout(task)),
            )
            res = task.round(main, mprompt, timeout=self.round_timeout(task),
                             label=f"step={step} merge")

            for _, wt in pairs:
                self._remove_worktree(task, wt)
            vcs.git(["worktree", "prune"], task.submit_dir)
            task.log(f"step summary: step={step} {' '.join(summary)} "
                     f"merge={res.kind} changed={res.changed}")

            if task.state_file("DONE").exists():
                task.log(f"DONE: {task.read_state('DONE')[:200]}")
                return task.finish("converged")
            # progress = touched the main working tree, or touched the required outputs
            # under state/ (re-planning counts as progress)
            progressed = res.changed or self._state_snapshot(task) != state_before
            if progressed:
                merge_idle = 0
            elif res.kind != "apifail":
                merge_idle += 1
                task.log(f"step {step} merge round made no progress (kind={res.kind}), "
                         f"consecutive {merge_idle}/{self.max_idle}")
                if merge_idle >= self.max_idle:
                    # not converged: a passive stall must not be sealed as final by the gate
                    # (see docstring)
                    return task.finish("stalled")
            # main is a single point of failure: if it is down nobody merges or writes
            # the next step, and running subs is just burning budget
            if main.fail_streak >= max_infra:
                return task.finish("infra_failure")
            if all(a.fail_streak >= max_infra for a in task.agents):
                return task.finish("infra_failure")

        task.finish("max_steps" if step >= max_steps else "budget_exhausted")
