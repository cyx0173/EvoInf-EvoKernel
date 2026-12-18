# Checkpointed challenger duel

This replacement uses a paired implementation tournament rather than another
continuation, planner, or feedback router:

```text
snapshot incumbent
       |
       v
MODEL_0_architecture_challenger (high; edit/test, no submit)
       |
       | archive MODEL_0 candidate, restore incumbent
       v
MODEL_1_surgical_challenger (high; edit/test, no submit)
       |
       +-- no valid fast certificate --> restore incumbent --+
       |                                                    |
       +-- one or two valid certificates                    |
                 | shell restores higher score              |
                 v                                           |
MODEL_1_winner_release (max; audit/refine, sole submitter)    |
       |                                                     |
       +-------------------- next duel <---------------------+
```

Both challengers perform real implementation work in `solution/`, sequentially
in the shared cell repo. They do not commit or submit. The runner archives the
MODEL_0 candidate, restores the exact pre-duel solution, and then runs MODEL_1, so
the second actor is a contrasting branch rather than a continuation of the
first actor's edits. It archives the MODEL_1 candidate as well.

For each actor, the shell records the pre-invocation `benchmark.csv` line count
and examines only rows appended during that invocation. A promotion certificate
requires a zero agent exit and a `mode=fast` row with a positive workload count,
all workloads passed, and finite positive `geomean_speedup`. If both candidates
have certificates, the higher geomean wins; an exact tie favors MODEL_0. If only
one has a certificate, it wins. If neither does, the incumbent is restored and
the next duel starts without buying a max-effort release turn. These local rows
only select an edge and a snapshot; external authoritative evidence alone
scores the workflow.

## Falsifiable token-efficiency hypothesis

The parent spent max effort on a serial MODEL_0-to-MODEL_1 handoff and reached its
best authoritative `all_geomean=17.369495194615535` at `467345199` real agent
tokens. A same-incumbent duel should reduce anchoring on the first actor's edit,
while two high-effort challenger turns cost less than two max turns and the max
release actor runs only after at least one complete fast certificate.

The primary hypothesis is satisfied only if this workflow records a
correctness-passed authoritative `all_geomean > 17.369495194615535` before
`467345199` cumulative real agent tokens; reaching that token count without the
strict score improvement falsifies it. The generation-3 early prediction is
`all_geomean > 4.234880084884857` before `18876059` tokens, strictly improving
the current non-dominated candidate-5 point. The control-mechanism prediction
is that at least three of the first four completed duels yield at least one
promotable fast certificate. Each claim is independently falsifiable from real
session tokens, controller transitions, and authoritative ledger rows.

## Exact structural diff from the frozen parent

- Remove `MODEL_0_explorer` (`MODEL_0/max`, generic actor) and `MODEL_1_optimizer`
  (`MODEL_1/max`, generic continuation actor).
- Add `MODEL_0_architecture_challenger` (`MODEL_0/high`, no-submit architecture actor),
  `MODEL_1_surgical_challenger` (`MODEL_1/high`, no-submit low-level actor), and
  `MODEL_1_winner_release` (`MODEL_1/max`, audit/integration and sole-submit actor).
- Replace the parent's two unconditional continuation edges with four edges:
  MODEL_0 completion to MODEL_1 after archive/restore; MODEL_1 to release when at least
  one valid per-visit fast certificate exists; its exact no-certificate
  complement back to MODEL_0 after incumbent restore; and release completion back
  to MODEL_0, restoring the promoted snapshot only when release exits nonzero.
- Replace shared-state handoff with fixed solution checkpointing. Both
  challengers start from the same incumbent, and only the deterministically
  selected archive becomes shared state for release.
- Change recurring efforts from `max/max` to `high/high` plus conditional
  `MODEL_1/max`; challengers cannot commit or submit, and judge use has one owner.
- Replace fixed five-second pauses with two seconds after success and capped
  `5/10/20`-second failure pacing. Use one tracked child and fixed overwritten
  archives, prompt, evidence, and transition files under `.runs/flow`.

This structure is distinct from generation 1's solution-fingerprint, stall,
failure-rescue, and model-ballot gates; generation 2's curricula, horizons,
quotas, maps, one-shot campaign, cadence, and paired advice join; and generation
3's authoritative event routers, tabu signatures, local full-result ratchet, and
single-owner loop. The branch compares two concrete checkpointed implementations
from the same incumbent, not plans, prose, file churn, historical best, or judge
feedback.

## Execution and safety contract

`run.sh` implements all nodes and edges as a serialized state machine. It uses
fixed tar archives only for `solution/`, validates that `solution` is a real
directory, and never rewrites benchmark or judge evidence. Signals terminate
the one active agent or pause. Agents work only through the shared cell repo;
implementation edits are confined to `solution/`; benchmark commands may append
their normal outputs; network downloads, detached processes, and edits to task,
workflow, workspace, benchmark machinery or records, judge state, ledgers,
datasets, references, baselines, submission transport, and harnesses are
forbidden. Workspace timeout, judge budget, parent comparison, and authoritative
evaluation remain external.
