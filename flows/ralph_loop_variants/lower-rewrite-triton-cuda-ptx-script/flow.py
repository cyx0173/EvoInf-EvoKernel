"""ralph_loop_staged -- the "script-controlled stages" version of multi-level lowering.

Same three stages as the `-prompt` version (high-level DSL -> CUDA C++ -> PTX), same stage-switching
rules, same prompt body; the only difference is **who decides and who enforces the stage switch**:
the `-prompt` version writes the rules into the prompt and relies on the agent checking `date -u`
itself (in practice tasks overran the gates); here this script decides and enforces the switch
between rounds, and the agent just works in the stage it is given.

Stage-switching rules shared by both versions (switch as soon as either holds):
  (a) this stage already has an official submission beating "this stage's entry score" by >=
      plateau_eps (default 0.02), and the last two submissions in this stage did not improve
      further;
  (b) time gates: once the task's remaining time drops to g2 / g3 of the total budget (default 2/3 /
      1/3), stage 2 / 3 must already be entered.
How the script version enforces them:
- The stage table (each stage's deadline = its gate) is computed at start; per-round cap =
  min(round_timeout, time to this stage's deadline): **a round never crosses a gate**; it is
  force-killed at the deadline and the next round's prompt states the new stage directly. If what is
  left of the current stage is less than min_round_secs, move to the next stage early. The TIMEOUT
  from a gate kill does not count toward the infrastructure circuit breaker (fail_streak) -- that is
  scheduling, not a failure.
- Condition (a) is checked from the ledger after every round (only this stage's eval_status=ok rows
  count); if it holds, switch early between rounds.
- Idle-based convergence is exactly as in ralph_loop / the `-prompt` version (max_idle consecutive
  zero-change rounds in any stage -> converged).
- Per-round reconciliation: check `[stage=...]` against the stage at **submission time**; if the new
  stage has no as-is yet (queued tickets included; `[stage=<stage>] as-is FAILED` written in JOURNAL
  counts as accounted for), remind in the next round's prompt, at most `as_is_reminders` times per
  stage (default 2). Remind and log to flow.log only; never block.
- Stage history goes to `logs/stages.json` (for humans; the script never reads it back) and into the
  `stages` field of flow_result.json.
- When the launcher restarts (budget recomputed), resume from the highest stage prefix already seen
  in the ledger; the agent never moves back.

Fork experiment ("lowering vs. no lowering"): A goes through all three stages; B forks off at the
moment A enters stage 2 and continues in stage 1; C forks off at the moment A enters stage 3 and
continues in stage 2. Four switches, all off by default, leave the behavior above unchanged:
- `checkpoint_on_advance: true`: on every stage switch (between rounds, before the next round
  starts) copy the task directory into a checkpoint `logs/checkpoints/NN-<old stage>-to-<new
  stage>/` (`task/` + `meta.json`; written as `.tmp` first, then renamed; meta holds the remaining
  budget and the next round's number). The fork run starts from here and sees a workspace
  byte-identical to what A's next round sees. Consumed by `tools/stage_fork.py`. Before copying,
  wait for this task's in-flight submissions to land (outbox/submit + queue/pending|running empty,
  at most `checkpoint_drain_secs`, default 900s) so the fork's ledger is not missing the last
  ticket; the wait counts against both sides' shared budget. Copy errors (files deleted concurrently
  / special files) are only recorded in meta's `copy_errors`; if the whole checkpoint fails it is
  only logged to flow.log and **this run carries on** (the stage switch is unaffected; this one fork
  point is just lost).
- `lock_stage: <stage label>`: this run stays in that stage throughout; neither stage-switch rule
  applies, and the stage block says "no more stage switches".
- `round_offset: N`: round numbers in the prompt start at N+1 (continuing A's JOURNAL numbering).
- `budget_total_secs`: the prompt's "total budget" shows this value (a fork run's budget is A's
  remaining budget, but the total is shown as A's). When the stage is not locked and it exceeds this
  run's budget (= resuming midway), the stage table is computed from it and then shifted by the
  `budget_total_secs - this run's budget` already used: the resumed run's gates line up with the
  original plan to the second (gates already passed take effect immediately).
There is also `fork_of` (recorded only, written to stages.json).
- `idle_advances: true`: when the stage is not locked and not the last one, `max_idle` consecutive
  zero-change rounds -> move to the next stage (writing a checkpoint) instead of ending the whole
  task as converged; every stage switch resets the idle counter. Motivation: in the last few minutes
  before a stage deadline the agent only updates notes, a round takes tens of seconds and is judged
  IDLE, and max_idle of those in a row used to mark a whole 12h task as converged (observed: a task
  ended this way 3 minutes before the stage-1 deadline). The prompt does not mention this, so the
  agent cannot use idling to switch stages.

Stage labels are read from `stages.json` in the same directory; the three `-script` flow.py files
are byte-identical.
"""

import datetime as _dt
import fnmatch
import json
import os
import pathlib
import re
import shutil
import time
import traceback

from hiker import util
from hiker.flow import Flow, TaskHandle, vcs
from hiker.flow.budget import TIMEOUT

STATE_INIT = """# STATE -- current best solution and conclusions

<!-- This is the cross-round memory. Update it at the end of each round: what the current
     implementation is, the best score, directions ruled out, next steps. -->

## Current implementation
(not started yet)

## Best score
(none yet)

## Ruled out / dead ends
(none)

## Next steps
Read SPEC.md and the task's reference first, and determine what kind of bottleneck it is.
"""

JOURNAL_INIT = """# JOURNAL -- per-round log

<!-- Append one entry per round: ### Round N (UTC) -- one-line conclusion;
     body: changes / data / conclusion / next steps. -->
"""

# stage 2 / 3 must already be entered once the remaining budget drops to these fractions
DEFAULT_STAGE_GATES = (2 / 3, 1 / 3)
DEFAULT_PLATEAU_EPS = 0.02               # condition (a) threshold; same 0.02 as the -prompt prompt
_STAGE_RE = re.compile(r"^\s*\[stage=([^\]\s]+)\]")
_AS_IS_RE = re.compile(r"\b(?:lowered|rewrite)\s+as-is\b", re.IGNORECASE)

# Not copied into checkpoints: A's own runtime state (round logs, in-flight tickets, outbox,
# gate verdict), plus large, regenerable profiling artifacts and temporary snapshots
CKPT_SKIP_TOP = frozenset({"logs", "queue", "outbox", "meta.json", "flow_result.json"})
CKPT_SKIP_GLOB = ("iket_out*", "*.ncu-rep", "*.nsys-rep", "*.pftrace", "*.pftrace.gz",
                  "*.trace.json", "__pycache__", ".snap-*", ".presnap-*", "*.lock")
CKPT_MAX_FILE_BYTES = 64 << 20
CKPT_DRAIN_SECS = 900.0                  # max wait for in-flight submissions to land on a switch
CKPT_DRAIN_POLL = 10.0


def stage_ends(total: float, gates) -> list:
    """Deadline of each stage (seconds since start).

    gates = remaining-budget fractions at which stage 2 / 3 must already be entered.
    """
    g2, g3 = (float(x) for x in gates)
    if not 1.0 > g2 > g3 > 0.0:
        raise ValueError(f"stage_gates must satisfy 1 > g2 > g3 > 0, got {gates!r}")
    return [total * (1 - g2), total * (1 - g3), total]


def gates_human(gates) -> str:
    g2, g3 = (float(x) for x in gates)
    return (f"enter stage 2 when the task's remaining time drops to {g2:.0%} of the total budget, "
            f"and stage 3 when it drops to {g3:.0%}")


def msg_stage(msg):
    m = _STAGE_RE.match(msg or "")
    return m.group(1) if m else None


def is_as_is(msg) -> bool:
    """This stage's as-is observation point: `lowered as-is` / `rewrite as-is`, and not a FAILED
    declaration."""
    return bool(_AS_IS_RE.search(msg or "")) and "FAILED" not in (msg or "")


def plateaued(entry: float, scores: list, eps: float = DEFAULT_PLATEAU_EPS) -> bool:
    """Condition (a): some submission in this stage beats the entry score by >= eps, and the last
    two did not exceed this stage's earlier best."""
    if len(scores) < 3 or max(scores) < entry + eps:
        return False
    before = max(scores[:-2])
    return before >= entry + eps and scores[-2] <= before and scores[-1] <= before


def _epoch(iso):
    try:
        return _dt.datetime.fromisoformat(iso.strip().rstrip("Z")).replace(
            tzinfo=_dt.timezone.utc).timestamp()
    except (AttributeError, ValueError):
        return None


def stage_at(entered: list, ts) -> int:
    """Which stage (0-based) time ts falls in; entered = entry time of each stage (epoch,
    increasing). A missing ts counts as the current stage."""
    if ts is None:
        return len(entered) - 1
    k = 0
    for i, e in enumerate(entered):
        if ts >= e:
            k = i
    return k


def _utc(t: float) -> str:
    return _dt.datetime.fromtimestamp(t, _dt.timezone.utc).strftime("%Y-%m-%dT%H:%MZ")


def _score(row):
    if row.get("eval_status") != "ok":
        return None
    try:
        return float(row.get("score_mean"))
    except (TypeError, ValueError):
        return None


def entry_score(rows: list, labels: list, k: int) -> float:
    """Rebuild "stage k's entry score" on resume / fork: the best successful score before stage k
    (including seed and unprefixed rows)."""
    def before(r):
        s = msg_stage(r.get("msg"))
        return s not in labels or labels.index(s) < k
    return max((s for s in (_score(r) for r in rows if before(r)) if s is not None), default=0.0)


def snapshot_task(task_dir, dest):
    """Copy the task directory into `dest/task/` as a forkable checkpoint.

    Returns (skipped, errors): files skipped for exceeding the size cap (relative paths), and files
    that failed to copy (concurrent deletion / special files etc.; copytree collects them without
    raising; the failed files are left out of the checkpoint, everything else is copied).

    Copied: submit/ (including .git and uncommitted workspace changes), state/, ledger/, evals/,
    task/, the agent's own work/, etc.; not copied: CKPT_SKIP_TOP (A's runtime state),
    CKPT_SKIP_GLOB (profiling artifacts / temporary snapshots / lock files), and any single file
    larger than CKPT_MAX_FILE_BYTES. The ledger CSVs are copied again under file_lock, so we never
    catch a half-written row the broker is appending.
    """
    task_dir, dest = pathlib.Path(task_dir), pathlib.Path(dest)
    skipped = []

    def ignore(d, names):
        out = set()
        top = pathlib.Path(d) == task_dir
        for nm in names:
            p = pathlib.Path(d) / nm
            if (top and nm in CKPT_SKIP_TOP) or any(fnmatch.fnmatch(nm, g) for g in CKPT_SKIP_GLOB):
                out.add(nm)
                continue
            try:
                if p.is_file() and not p.is_symlink() and p.stat().st_size > CKPT_MAX_FILE_BYTES:
                    out.add(nm)
                    skipped.append(str(p.relative_to(task_dir)))
            except OSError:
                out.add(nm)
        return out

    errors = []
    try:
        shutil.copytree(task_dir, dest / "task", symlinks=True, ignore=ignore)
    except shutil.Error as e:
        errors = [f"{a}: {why}" for a, _, why in e.args[0]]
    for src in sorted((task_dir / "ledger").glob("*.csv")):
        try:
            with util.file_lock(src):
                shutil.copy2(src, dest / "task" / "ledger" / src.name)
        except OSError as e:
            errors.append(f"{src}: {e}")
    return skipped, errors


def inflight(task_dir) -> int:
    """This task's submissions that have not landed yet: uncollected in the outbox + queued /
    being evaluated."""
    task_dir = pathlib.Path(task_dir)
    n = 0
    for d in ("outbox/submit", "queue/pending", "queue/running"):
        p = task_dir / d
        if p.is_dir():
            n += sum(1 for f in p.iterdir() if f.suffix in (".json", ".claimed"))
    return n


class RalphLoopStaged(Flow):
    name = "ralph_loop_staged"

    def _labels(self) -> list:
        labels = json.loads((self.flow_dir / "stages.json").read_text())["labels"]
        if len(labels) != 3:
            raise ValueError(f"stages.json must have exactly 3 stage labels, got {labels!r}")
        return labels

    def run(self, task: TaskHandle) -> None:
        from hiker.orchestrator import ledger
        from hiker.submit import queue

        task.ensure_state("STATE.md", STATE_INIT)
        task.ensure_state("JOURNAL.md", JOURNAL_INIT)
        agent = task.agents[0]
        labels = self._labels()
        gates = self.cfg.get("stage_gates", DEFAULT_STAGE_GATES)
        eps = float(self.cfg.get("plateau_eps", DEFAULT_PLATEAU_EPS))
        max_remind = int(self.cfg.get("as_is_reminders", 2))
        lock = self.cfg.get("lock_stage")
        if lock is not None and lock not in labels:
            raise ValueError(f"lock_stage must be one of {labels}, got {lock!r}")
        offset = int(self.cfg.get("round_offset", 0))
        shown_total = float(self.cfg.get("budget_total_secs") or task.budget.total)
        t0 = task.budget.t0
        ckpts: list = []

        def best_score():
            row = ledger.best_row(task.dir)
            return float(row["score_mean"]) if row else 0.0

        rows0 = ledger.submissions(task.dir)
        if lock is not None:
            stage = labels.index(lock)
            ends = [task.budget.total] * 3          # a locked stage lasts until the task ends
            reason = "run locked to this stage"
        else:
            # resuming midway: lay out stages on the original total, then shift off the used part
            if shown_total > task.budget.total:
                used = shown_total - task.budget.total
                ends = [max(0.0, e - used) for e in stage_ends(shown_total, gates)]
                ends[2] = task.budget.total
            else:
                ends = stage_ends(task.budget.total, gates)
            # resume: highest stage prefix seen in the ledger (a launcher restart recomputes the
            # budget, but the agent must not move back)
            seen_stages = [labels.index(s) for s in (msg_stage(r.get("msg")) for r in rows0)
                           if s in labels]
            stage = max(seen_stages, default=0)
            reason = "resume (highest stage prefix seen in ledger)" if seen_stages else "start"
        cur_rows = [r for r in rows0 if msg_stage(r.get("msg")) == labels[stage]]
        entry = (best_score() if stage == 0 and lock is None
                 else entry_score(rows0, labels, stage))
        st = {"stage": stage, "rows": cur_rows, "first": not cur_rows, "reminded": 0,
              "entry": entry, "warnings": [], "n": 0}
        history = [{"stage": labels[stage], "entered_utc": _utc(t0), "reason": reason,
                    "entry_score": entry}]
        entered = [t0] * (stage + 1)                # stage entry times (epoch), for reconciling
        seen = len(rows0)                           # rows already reconciled (incl. seed)

        def dump():
            k = st["stage"]
            data = {"labels": labels, "gates": list(gates),
                    "deadlines_utc": ([_utc(t0 + ends[k])] if lock is not None
                                      else [_utc(t0 + e) for e in ends]),
                    "current": labels[k], "history": history, "lock_stage": lock,
                    "round_offset": offset, "fork_of": self.cfg.get("fork_of"),
                    "checkpoints": ckpts}
            util.write_json(task.dir / "logs" / "stages.json", data)
            task.flow_extra = {"stages": data}      # the launcher writes this into flow_result.json

        def drain() -> float:
            limit = float(self.cfg.get("checkpoint_drain_secs", CKPT_DRAIN_SECS))
            poll = float(self.cfg.get("checkpoint_drain_poll", CKPT_DRAIN_POLL))
            t_start, n0 = time.time(), inflight(task.dir)
            while inflight(task.dir) and time.time() - t_start < limit:
                time.sleep(poll)
            left = inflight(task.dir)
            waited = time.time() - t_start
            if n0:
                task.log(f"fork checkpoint: waiting for in-flight submissions to land: "
                         f"{n0} ticket(s), waited {waited:.0f}s"
                         + (f", {left} still not landed (limit reached, giving up)"
                            if left else ""))
            return waited

        def checkpoint(to_k: int, why: str):
            name = f"{len(ckpts) + 1:02d}-{labels[st['stage']]}-to-{labels[to_k]}"
            root = task.dir / "logs" / "checkpoints"
            tmp, final = root / (name + ".tmp"), root / name
            try:
                waited = drain()
                shutil.rmtree(tmp, ignore_errors=True)
                tmp.mkdir(parents=True)
                skipped, errors = snapshot_task(task.dir, tmp)
                util.write_json(tmp / "meta.json", {
                    "from_stage": labels[st["stage"]], "to_stage": labels[to_k], "reason": why,
                    "at_utc": util.now_iso(), "elapsed_s": round(task.budget.elapsed, 1),
                    "remaining_s": round(task.budget.remaining, 1), "budget_total_s": shown_total,
                    "round_offset": offset + st["n"], "next_round": offset + st["n"] + 1,
                    "head": vcs.head(task.submit_dir), "best_score": best_score(),
                    "task_dir": str(task.dir), "skipped": skipped, "copy_errors": errors,
                    "drain_wait_s": round(waited, 1), "inflight_left": inflight(task.dir)})
                os.replace(tmp, final)
            except Exception:
                task.log(f"fork checkpoint {name} failed (this run switches stages and continues "
                         "as usual; no fork point here):\n"
                         + traceback.format_exc())
                return
            ckpts.append(name)
            task.log(f"fork checkpoint {name}: remaining {util.human_secs(task.budget.remaining)}, "
                     f"next ROUND={offset + st['n'] + 1}"
                     + (f", skipped large files {skipped}" if skipped else "")
                     + (f", {len(errors)} file(s) failed to copy (see meta.json)"
                        if errors else ""))

        def advance(why: str):
            if self.cfg.get("checkpoint_on_advance"):
                checkpoint(st["stage"] + 1, why)
            st["stage"] += 1
            st.update(rows=[], first=True, reminded=0, entry=best_score())
            if self.cfg.get("idle_advances"):
                task.idle_streak = 0                # new stage = new work, idle count restarts
            entered.append(task.budget.t0 + task.budget.elapsed)
            history.append({"stage": labels[st["stage"]], "entered_utc": _utc(entered[-1]),
                            "reason": why, "entry_score": st["entry"]})
            task.log(f"entered stage {labels[st['stage']]} (reason: {why}; "
                     f"entry score {st['entry']:.4f}; "
                     f"stage deadline {_utc(t0 + ends[st['stage']])})")
            dump()

        def as_is_done(lab: str) -> bool:
            if any(is_as_is(r.get("msg")) for r in st["rows"]):
                return True
            inflight = [queue.qdir(task.dir, s) for s in (queue.PENDING, queue.RUNNING)]
            for d in inflight:
                for f in d.glob("*.json"):
                    p = util.read_json(f, {}) or {}
                    if (msg_stage(p.get("msg")) == lab and is_as_is(p.get("msg"))
                            and (_epoch(p.get("enqueued_at")) or 0) >= entered[-1]):
                        return True
            return f"[stage={lab}] as-is FAILED" in task.read_state("JOURNAL.md")

        dump()
        if lock is not None:
            task.log(f"run locked to {lock}, no stage switches (deadline {_utc(t0 + ends[stage])}; "
                     f"rounds numbered from {offset + 1}; forked from {self.cfg.get('fork_of')})")
        else:
            task.log(f"stage table {self._table(labels, ends, t0)} (rule: {gates_human(gates)}; "
                     f"condition (a) threshold {eps})")
        while task.budget.remaining > self.min_round_secs:
            while (lock is None and st["stage"] < 2
                   and ends[st["stage"]] - task.budget.elapsed < self.min_round_secs):
                advance("time gate")
            k = st["stage"]
            lab = labels[k]
            stage_left = ends[k] - task.budget.elapsed
            rt = min(self.round_timeout(task), stage_left)
            cut_by_stage = lock is None and k < 2 and rt >= stage_left - 1
            notes = []
            if lock is None and k > 0 and st["first"]:
                # previous stage's best = successful rows submitted during the previous stage with
                # that stage's prefix (mislabeled tickets excluded)
                prev = [r for r in ledger.submissions(task.dir)
                        if msg_stage(r.get("msg")) == labels[k - 1] and _score(r) is not None
                        and stage_at(entered[:k], _epoch(r.get("ts_submit") or "")) == k - 1]
                best_prev = max(prev, key=_score) if prev else None
                notes.append(f"- ⚠️ **This is the first round after entering `{lab}`**: "
                             f"following the stage-switching rules above, first build and "
                             f"submit this stage's as-is version, then start optimizing. The "
                             f"starting point is the best version of the previous stage "
                             f"`{labels[k - 1]}`"
                             + (f": commit `{best_prev.get('commit', '')[:8]}` "
                                f"(official {_score(best_prev):.4f})." if best_prev else
                                " (the previous stage has no successful official submission; "
                                "use the current workspace version)."))
            elif k > 0 and not as_is_done(lab) and st["reminded"] < max_remind:
                st["reminded"] += 1
                notes.append(f"- ⚠️ This stage has no as-is submission yet (`[stage={lab}]` with "
                             f"`lowered as-is` / `rewrite as-is` in the message); add that row "
                             f"first. If it really cannot be fixed, write "
                             f"`[stage={lab}] as-is FAILED` + the reason in JOURNAL, "
                             f"then optimize directly.")
            notes += [f"- ⚠️ Reconciliation mismatch: {w}. Correct it to the scheduled stage; "
                      f"do not switch stages early, and do not submit the previous stage's "
                      f"language."
                      for w in st["warnings"]]
            st["n"] += 1
            if lock is not None:
                block = self._lock_block(labels, k, ends[k], t0, stage_left, notes)
                gates_text = (f"not applicable to this run: it stays in `{lab}` throughout, "
                              "and the scheduler will not switch stages again")
            else:
                block = self._stage_block(labels, k, ends, t0, stage_left, history[-1], gates,
                                          notes)
                gates_text = gates_human(gates)
            task.log(f"round {len(task.rounds) + 1} dispatch stage={lab} "
                     f"deadline {_utc(t0 + ends[k])} notes={len(notes)}"
                     + (": " + " | ".join(x[4:60] for x in notes) if notes else ""))
            prompt = task.render("round.md", ROUND=offset + st["n"], AGENT_NAME=agent.name,
                                 ROUND_HUMAN=util.human_secs(rt), STAGE_BLOCK=block,
                                 GATES_HUMAN=gates_text,
                                 BUDGET_HUMAN=util.human_secs(shown_total))
            res = task.round(agent, prompt, timeout=rt, label=f"stage={lab}")
            st["first"] = False
            if res.kind == TIMEOUT and cut_by_stage and agent.fail_streak > 0:
                agent.fail_streak -= 1              # a gate kill is scheduling, not a failure
                task.log(f"round killed at the {lab} deadline (scheduling); "
                         "not counted toward the infra breaker")

            # reconciliation: check [stage=...] of rows that landed this round against the stage at
            # **submission time** (rows land only after evaluation: a ticket submitted at the end of
            # the previous stage may only show up in the new stage's first round, so it must not be
            # judged against the current stage)
            rows = ledger.submissions(task.dir)
            new, seen = rows[seen:], len(rows)
            st["warnings"] = []
            for r in new:
                at = stage_at(entered, _epoch(r.get("ts_submit") or ""))
                if at == k:
                    st["rows"].append(r)
                got = msg_stage(r.get("msg", ""))
                if got != labels[at]:
                    w = (f"submission seq={r.get('seq')} commit={r.get('commit', '')[:8]} has "
                         f"message prefix `[stage={got}]`, but the scheduled stage at submission "
                         f"time was `{labels[at]}`")
                    st["warnings"].append(w)
                    task.log("Stage reconciliation mismatch: " + w)

            if task.idle_streak >= self.max_idle:   # by default same as ralph_loop / -prompt
                if self.cfg.get("idle_advances") and lock is None and st["stage"] < 2:
                    advance(f"{task.idle_streak} consecutive rounds with no changes in this stage")
                    continue
                task.log(f"{task.idle_streak} consecutive rounds with no changes, converged")
                return task.finish("converged")
            if agent.fail_streak >= int(self.cfg.get("max_infra_streak", 5)):
                return task.finish("infra_failure")
            scores = [s for s in (_score(r) for r in st["rows"]
                                  if msg_stage(r.get("msg")) == lab) if s is not None]
            if lock is None and k < 2 and plateaued(st["entry"], scores, eps):
                advance(f"condition (a): stage best {max(scores):.4f} >= entry score "
                        f"{st['entry']:.4f} + {eps}, and the last two did not improve")
        task.finish("budget_exhausted")

    @staticmethod
    def _table(labels, ends, t0) -> str:
        return " / ".join(f"`{x}` until {_utc(t0 + e)}" for x, e in zip(labels, ends))

    @staticmethod
    def _stage_block(labels, k, ends, t0, stage_left, last, gates, notes) -> str:
        lab = labels[k]
        nxt = f", then `{labels[k + 1]}` starts automatically" if k < 2 else " (end of task)"
        lines = [
            f"**Current stage: `{lab}` (stage {k + 1}/3)**, entered {last['entered_utc']} "
            f"(reason: {last['reason']}; entry score {last['entry_score']:.4f}).",
            f"This stage's hard deadline is **{_utc(t0 + ends[k])}** "
            f"({util.human_secs(stage_left)} left); at that point this round's process is "
            f"force-killed{nxt}; if condition (a) holds, the script switches stages early "
            f"between rounds.",
            "Stage table for this run (hard deadline of each stage): "
            + RalphLoopStaged._table(labels, ends, t0) + f" ({gates_human(gates)}).",
            f"In this stage every `hiker submit -m` message must start with `[stage={lab}]`.",
        ]
        return "\n".join(lines + notes)

    @staticmethod
    def _lock_block(labels, k, end, t0, left, notes) -> str:
        lab = labels[k]
        others = " / ".join(f"`{x}`" for x in labels if x != lab)
        lines = [
            f"**Current stage: `{lab}` (this run stays in this stage throughout, "
            f"until the task ends)**.",
            f"This run no longer switches stages: rules (a) and (b) under \"When to switch\" "
            f"above, and the approach of the other stages ({others}), do not apply to this run; "
            f"the deliverable must stay in `{lab}`'s language and may not switch to another "
            f"stage's language.",
            f"Task deadline **{_utc(t0 + end)}** ({util.human_secs(left)} left); after each round "
            f"is force-killed at its cap, the next round continues in `{lab}`.",
            f"In this stage every `hiker submit -m` message must start with `[stage={lab}]`.",
        ]
        return "\n".join(lines + notes)
