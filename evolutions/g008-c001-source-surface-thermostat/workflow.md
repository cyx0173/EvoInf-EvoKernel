# Source-surface thermostat

`lite-g008-c001-source-surface-thermostat` controls implementation breadth
instead of trying to predict solution quality:

```text
                         surface >= ceil(9 * floor / 8)
                    +--> MODEL_0/high compactor ------+
                    |                                  |
source census ------+                                  +--> MODEL_1/max release owner --+
                    |                                  |                               |
                    +--> MODEL_0/high frontier builder --+                             |
                         complementary condition                                       |
                    ^                                                                  |
                    +------------------------------------------------------------------+
```

The shell measures `solution/` as the total bytes of regular files plus 4096
units per regular file, excluding `__pycache__` and `.pyc` files. It retains the
smallest observed positive value as a monotone floor. At or above 9/8 of that
floor it asks MODEL_0 to compact redundant implementation surface without
sacrificing useful specialization. Below the threshold it asks MODEL_0 to pursue
one concrete frontier experiment. Both roles edit and test only the live shared
solution and neither may commit or submit. MODEL_1 then reconciles the work,
repairs it, continues optimization, and is the only release owner.

The metric is only a dispatch signal; it is never a quality score or a deletion
target. The compactor is explicitly required to preserve correctness and useful
performance structure. MODEL_1 remains free to reject, repair, or expand MODEL_0's
work when the repository evidence warrants it.

## Falsifiable token-efficiency hypothesis

The frozen parent gives two generic max-effort actors unrestricted recurrent
turns. Kernel campaigns can accumulate redundant variants and compatibility
paths; later actors then spend tokens re-reading and repairing a widening source
surface. A monotone source-surface floor with a 9/8 pressure threshold should
keep MODEL_0 on concrete frontier work while the representation is compact and
switch the same lower-cost MODEL_0/high budget to compaction only after breadth has
materially expanded. A max-effort MODEL_1 release owner should therefore inherit
less coordination debt without losing cross-model architectural diversity.

The short-horizon claim is a correctness-passed authoritative `all_geomean`
strictly greater than generation 7's `5.705814341729096` before `50083901`
cumulative real agent tokens. The middle claim is strictly greater than
`7.71163654974875` before `60825682` tokens. The primary claim is strictly
greater than the frozen parent's `17.369495194615535` before `467345199`
tokens. Reaching any boundary without its strict score improvement falsifies
that claim. Only external authoritative ledger rows and real session-token
accounting satisfy these claims; source-surface receipts and local tests do not.

The control mechanism is separately auditable: each census records the current
surface, floor, threshold, and chosen edge, and each MODEL_0 visit records its
before/after surface. It is falsified as a useful pressure response if the first
three compactor visits all leave surface unchanged or larger. This mechanism
test does not substitute for the authoritative score tests.

## Exact structural diff from the frozen parent

- Change the entry from `MODEL_0_explorer` to the shell-only
  `complexity_census` router.
- Remove generic `MODEL_0_explorer` (`MODEL_0`, max, actor) and generic
  `MODEL_1_optimizer` (`MODEL_1`, max, actor).
- Add `MODEL_0_frontier_builder` (`MODEL_0`, high, concrete frontier actor),
  `MODEL_0_surface_compactor` (`MODEL_0`, high, correctness-preserving compaction
  actor), and `MODEL_1_release_owner` (`MODEL_1`, max, sole commit/submit actor).
- Add the zero-agent-token `complexity_census` controller.
- Remove parent edges `MODEL_0_explorer -> MODEL_1_optimizer` and
  `MODEL_1_optimizer -> MODEL_0_explorer`.
- Add complementary census edges to the two MODEL_0 roles, both MODEL_0-to-MODEL_1
  convergence edges, and `MODEL_1_release_owner -> complexity_census` after
  process exit and bounded pacing.
- Reduce every recurrent MODEL_0 invocation from max to high while retaining the
  MODEL_1 release turn at max.
- Add a fixed monotone surface floor, exact integer 9/8 threshold, overwritten
  census/transition receipts, one tracked child, signal cleanup, two-second
  success pacing, and capped `5/10/20`-second failure backoff.

This is not a generation 1 change/stall escalator: any content may change on
either branch and the route depends on magnitude relative to a monotone
complexity floor. It has no generation 2 fixed curriculum, quota, workload
train, or hypothesis join; visits are selected by current pressure. It does not
use generation 3 scores, feedback, tabu memory, continuation, or challenger
selection; generation 4 service time, reproducibility, quorum, or verification
debt; generation 5 snapshots, shadows, relays, or resumed sessions; generation
6 quarantine, escrow, content sampling, races, or rollback; or generation 7
cohabitation, token pressure, inline consultation, live weaving, submission
preemption, or path leases. Source breadth is the sole routing variable.

## Runtime and safety contract

The runner resolves the single shared cell repository and runs every actor from
it. Controller state is confined to `.runs/flow`; ordinary model session state
uses `.runs/MODEL_1`, and the optional MODEL_0 provider environment is sourced when
present. Exactly one model child or bounded pause is active. Signals terminate
and reap that child.

Agents use only existing local repository tools. They may inspect, edit, and
test the solution, and only MODEL_1 may use the repository's normal commit and
submission path. They may not use the network, download or install anything,
start detached work, or edit task/workspace configuration, benchmark or judge
code/data, ledgers, datasets, references, baselines, submission transport, or
evaluation harnesses. Workspace timeout, judge budget, token accounting,
correctness, and authoritative scoring remain external.
