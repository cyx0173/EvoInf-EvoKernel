# Bounded lineage recombination loop

`lite-g009-c001-lineage-recombination-loop` uses repository ancestry as a
small, read-only memory of mechanisms that fresh agents would otherwise forget:

```text
lineage_inventory (shell; last <=12 first-parent solution commits)
        |
        v
MODEL_0_lineage_recombiner (high; inspect history, adapt one idea, edit/test)
        |
        v
MODEL_1_incumbent_hardener (max; validate/compound; sole commit/submit owner)
        |
        +----------------------------------------------------------> repeat
```

The inventory is not an archive of candidate files and is never a source of
automatic selection. It contains bounded Git metadata only. MODEL_0 can use normal
read-only `git show`, `git diff`, and `git log` inspection, but works directly on
the sole live solution and may not checkout, reset, revert, cherry-pick, create a
worktree, or restore an ancestor. MODEL_1 receives that exact live state and owns
release. All invocations are fresh and serialized.

## Falsifiable token-efficiency hypothesis

The frozen parent eventually reached authoritative `all_geomean`
`17.369495194615535`, but required `467345199` real agent tokens. Its fresh
generic actors can rediscover an optimization or abandon a useful mechanism
without a compact view of how the incumbent evolved. Prior children improved
early efficiency but plateaued: generation 5's snapshot lookahead reached the
best child score `7.71163654974875` at `60825682` tokens, while generation 8's
best subtractive ring rose only from `4.082287262694606` to
`4.663971685760057` at `51929810` tokens.

The hypothesis is that a bounded ancestry inventory plus explicit
mechanism-level recombination will preserve cumulative innovation across fresh
contexts. MODEL_0/high spends fewer tokens than the parent's MODEL_0/max turn and
searches for a concrete lost complement; MODEL_1/max retains deep convergence and
sole release authority.

The short-horizon claim is a correctness-passed authoritative `all_geomean`
strictly greater than `7.71163654974875` before `60825682` cumulative real agent
tokens. The middle claim is strictly greater than the frozen-parent frontier
value `12.45166750624678` before `102447076` tokens. The primary claim is
strictly greater than `17.369495194615535` before `467345199` tokens. Reaching a
token boundary without its strict score improvement falsifies that claim. Only
external authoritative ledger rows and real MODEL_0/MODEL_1 session accounting can
satisfy these claims; lineage metadata, local tests, commits, and model text
cannot.

## Exact structural diff from the frozen parent

- Change entry `MODEL_0_explorer` to the zero-agent-token controller
  `lineage_inventory`.
- Remove generic `MODEL_0_explorer` (`MODEL_0`, max) and `MODEL_1_optimizer` (`MODEL_1`,
  max).
- Add `MODEL_0_lineage_recombiner` (`MODEL_0`, high), a live actor with no commit or
  submission authority.
- Add `MODEL_1_incumbent_hardener` (`MODEL_1`, max), the sole commit/submission
  owner.
- Add `lineage_inventory`, which overwrites a fixed metadata inventory and
  launches no backend.
- Replace the two parent edges with the three-edge branch-free ring
  `lineage_inventory -> MODEL_0_lineage_recombiner -> MODEL_1_incumbent_hardener ->
  lineage_inventory`.
- Reduce the MODEL_0 effort from max to high; retain MODEL_1 max.
- Replace generic alternation with ancestry-guided recombination, fixed
  overwritten prompts/outputs/receipts, one tracked child, signal cleanup, and
  capped `5/10/20`-second failure backoff with two-second success pacing.

This is not a light variant of any generation-8 family: no file/byte/line count
is taken, nothing is subtracted or rebuilt by controller policy, no actor is
preempted, no path intent is declared, and no Git cleanliness or commit
predicate admits an effort tier. It also avoids generations 1–7's change/stall
gates, curricula, score feedback, ballots, duration or token allocation,
snapshots, semantic relays, persistent sessions, candidate escrow, rollback,
content sampling, races, concurrency, source leases, and submission interrupts.
History is passive bounded memory; every outcome follows the same ring.

## Runtime and safety contract

The runner resolves the shared cell repository and runs agents only there.
Controller files live under `.runs/flow` and are atomically overwritten. The
controller reads local Git ancestry only; it never reads or edits benchmark or
judge state, ledgers, harnesses, tasks, workspace configuration, datasets,
references, baselines, or submission transport.

Agents may inspect, edit, test, commit, and submit only through repository
mechanisms and only to the extent their node permits. They may use existing
local tools but may not use the network, download or install anything, start
detached work, create alternate candidate copies, or edit evaluation machinery.
Workspace timeout, judge budget, correctness, authoritative scoring, early stop,
and token accounting remain external.
