# g008-r001: Commit-coherence admission valve

`lite-g008-r001-coherence-admission-valve` tests whether expensive continuation is
most useful after an agent has transferred an atomic, auditable repository state.
It is a serialized live-repository loop:

1. `MODEL_0_commit_owner` runs `MODEL_0` at max effort for one complete optimization,
   validation, and optional release turn. Before the invocation, the controller
   records the current commit.
2. `coherence_probe` reads Git state after MODEL_0 exits. It emits `SEALED` only if the
   process succeeded, `HEAD` advanced along the original ancestry, `solution/` is
   clean including untracked files, and no Git operation is open. Every other
   observable outcome is `OPEN`.
3. `SEALED` dispatches `MODEL_1_sealed_amplifier` at max effort to audit and compound
   from the coherent committed delta.
4. `OPEN` dispatches `MODEL_1_open_closer` at high effort to finish, repair, simplify,
   or discard incomplete custody without paying for another unconditional max turn.
5. Either MODEL_1 node returns to a fresh MODEL_0 ownership epoch after bounded pacing.

The gate says nothing about whether an optimization is good. A clean new commit is
only a handoff-coherence signal; MODEL_1 must still inspect and test it. Conversely,
dirty or failed work is retained rather than automatically reverted, so the closure
node can recover useful partial implementation. The shell never commits, resets,
checks out, copies, leases, or otherwise changes the solution.

## Falsifiable token-efficiency hypothesis

Max-effort MODEL_1 reasoning is more productive when it begins from a new atomic
commit than when it must first infer the boundary of an unfinished MODEL_0 turn.
Admission by commit coherence, with high-effort closure for the complement, should
reduce reconstruction tokens without suppressing MODEL_0's strongest exploration.
The workflow predicts:

- a correctness-passed authoritative `all_geomean` strictly above
  `2.719453382433761` before `11,086,107` cumulative real MODEL_0/MODEL_1 tokens;
- a correctness-passed authoritative `all_geomean` strictly above
  `4.584298126543323` before `36,761,995` cumulative real tokens; and
- a correctness-passed authoritative `all_geomean` strictly above the frozen
  parent's `17.369495194615535` before `467,345,199` cumulative real tokens.

Reaching any token boundary without its corresponding strict authoritative score
improvement falsifies that claim. The control mechanism is independently falsified
if fewer than two of the first four completed MODEL_0 visits produce `SEALED`, or if a
`SEALED` receipt is emitted while its declared Git predicate is false. Local tests,
commits, receipt counts, and model assertions cannot satisfy a score claim.

This directly addresses the stopped generation-8 turnstile: its fifth authoritative
score was `2.8353582528459653`, after earlier scores `1.1042518845815803`,
`1.5699234161709725`, `1.5835779675278236`, and `2.1314987942378134`. This mutation
uses neither deadlines nor process preemption; process exit only closes an actor
node, while repository custody selects the MODEL_1 effort.

## Exact structural diff from the frozen parent

- Remove `MODEL_0_explorer:MODEL_0/max/generic actor` and
  `MODEL_1_optimizer:MODEL_1/max/generic actor`.
- Add `MODEL_0_commit_owner:MODEL_0/max/actor` with complete-turn custody and permission
  to commit or submit only justified coherent work.
- Add `coherence_probe:controller`, which implements the closed `SEALED`/`OPEN`
  predicate over integer exit status, commit advancement and ancestry,
  `solution/` cleanliness, and absence of Git-operation markers.
- Add `MODEL_1_sealed_amplifier:MODEL_1/max/actor` for a new clean descendant commit.
- Add `MODEL_1_open_closer:MODEL_1/high/actor` for the deterministic complement.
- Remove parent edges `MODEL_0_explorer -> MODEL_1_optimizer` and
  `MODEL_1_optimizer -> MODEL_0_explorer`.
- Add the five edges declared in `graph.yaml`: MODEL_0 to probe, two total probe
  branches, and both MODEL_1 branches back to MODEL_0.
- Replace unconditional max/max alternation with max MODEL_0 plus conditionally max or
  high MODEL_1. Replace fixed five-second sleeps with two-second success pacing and
  capped 5/10/20-second process-failure backoff.

This is not a generation-1 source-change or stall gate: a large changed tree is
`OPEN` until it is committed and clean, while a substantial committed delta is
`SEALED`; source fingerprints and change magnitude are never computed. It is not a
reproducibility or release-quality check, because no test result or score is read.
It is not write-ahead intent: there is no declaration, path admission, or subset
comparison. It is not escrow, rollback, a candidate duel, a source lease, a
submission boundary, or an asymmetric deadline; the live tree is never copied or
altered by the controller and model calls are not preempted.

## Runtime and safety

`run.sh` resolves the one shared cell Git repository, invokes every actor from that
repository, and keeps controller state under the cell's `.runs/flow`. It uses the
fixed allowed model commands, `.runs/MODEL_1` as `MODEL_1_HOME`, and optionally loads
`.runs/MODEL_0/provider.env`. Signal handlers terminate and reap the active child.
Prompts forbid downloads, dependency installation, background work, and manual
edits to task, benchmark, judge, ledger, dataset, reference, workspace-control, or
evaluation-harness artifacts. Agents may edit, test, commit, and submit only through
the shared repository. Workspace timeout and judge limits remain external.
