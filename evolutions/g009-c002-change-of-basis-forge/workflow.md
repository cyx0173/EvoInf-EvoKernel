# Change-of-basis forge

`lite-g009-c002-change-of-basis-forge` applies two different search operators
to the one live incumbent:

```text
MODEL_0_basis_rotator (high; equivalent representation edit/test; no release)
        |
        v
MODEL_1_basis_exploiter (max; measured optimization; sole release) --+--> repeat
```

MODEL_0 does not scout, review, simplify, propose an alternate candidate, or
select a route. It edits the live implementation once per visit, but its target
is deliberately orthogonal to immediate speedup: preserve the intended
algorithm, supported specialization coverage, and public interfaces while
changing one deeply coupled representation boundary. Examples of a basis are
indexing and traversal form, logical-to-physical layout, staging boundary,
control decomposition, or equivalent dataflow. The examples are not a fixed
curriculum; MODEL_0 chooses one boundary from the current source and evidence.

MODEL_1 then reads the actual live repository rather than a memo or ballot. It
determines whether the new form exposes better fusion, scheduling, memory
behavior, vectorization, or code generation, performs the performance-bearing
work, tests it, and is the only actor allowed to commit or submit. A failed
model process changes pacing only; it never changes the next role.

## Falsifiable token-efficiency hypothesis

The frozen parent asks both max-effort actors to discover a representation and
optimize it in the same turn. Historical children often made inexpensive early
progress but plateaued: the best evolved result was `7.71163654974875` at
`60825682` real tokens, whereas the parent eventually reached
`17.369495194615535` only at `467345199` tokens. The proposed mechanism is that
local optima partly arise because a performance edit must also pay the risk and
reasoning cost of changing representation. A dedicated high-effort equivalence
move can cross that representation barrier without creating a second candidate
or asking a max-effort turn to rediscover the task; the following MODEL_1/max turn
can spend its deep reasoning on exploiting the new lowering.

The middle claim is a correctness-passed authoritative `all_geomean` strictly
greater than `7.71163654974875` before `60825682` cumulative real MODEL_0 and
MODEL_1 session tokens. The primary claim is a correctness-passed authoritative
`all_geomean` strictly greater than the frozen parent's
`17.369495194615535` before `467345199` cumulative real tokens. Reaching either
token boundary without its strict score improvement falsifies that claim.
Only external authoritative ledger rows joined to real session-token snapshots
can satisfy either claim; local tests, commits, stdout, or controller receipts
cannot.

This is not a subtractive or rebuild oscillator. MODEL_0 is expressly prohibited
from obtaining its transformation by pruning workload coverage, stripping
specializations, creating a clean-room replacement, or keeping cohabiting
alternatives. It changes representation in place while holding intended
semantics fixed. It is also not a curriculum or semantic relay: there is no
numbered workload schedule and no model text is fed to the other model.

## Exact structural diff from the frozen parent

- Replace `MODEL_0_explorer` (`MODEL_0`, max, generic actor with release authority)
  with `MODEL_0_basis_rotator` (`MODEL_0`, high, semantics-preserving live actor with
  no commit or submission authority).
- Replace `MODEL_1_optimizer` (`MODEL_1`, max, generic actor) with
  `MODEL_1_basis_exploiter` (`MODEL_1`, max, grounded performance exploiter and sole
  committer/submitter).
- Replace edges `MODEL_0_explorer -> MODEL_1_optimizer` and
  `MODEL_1_optimizer -> MODEL_0_explorer` with
  `MODEL_0_basis_rotator -> MODEL_1_basis_exploiter` and
  `MODEL_1_basis_exploiter -> MODEL_0_basis_rotator`.
- Retain a branch-free two-node cycle, but change its search semantics from two
  generic performance actors to an equivalence move followed by an exploitation
  move; reduce recurrent MODEL_0 effort from max to high and centralize release in
  MODEL_1.
- Replace the parent's unqualified fixed sleeps with two-second all-success
  pacing and capped `5/10/20`-second failure backoff. Add fixed overwritten
  prompt, output, epoch, and transition files plus tracked-child signal cleanup.

Unlike generations 1–4, no file-change, failure, ballot, schema, quota,
workload, score, novelty, duration, service, reproducibility, quorum, or
verification condition chooses a role. Unlike generations 5–7, there is no
snapshot, concurrency, shadow, semantic packet, persistent session, escrow,
content sampler, preflight race, rollback, token governor, interrupt, live
weave, submission event, or source lease. Unlike generation 8, there is no
source-surface thermostat, subtractive regularization/rebuild, deadline,
write-ahead intent, or commit-coherence admission.

## Runtime and safety contract

The runner resolves the single shared Git repository and invokes one fresh
agent at a time from that repository. It stores only fixed controller artifacts
under `.runs/flow`; model stdout is captured for audit and never injected into
the successor prompt. It does not read, score, compare, copy, restore, or lease
solution state and does not read or edit benchmark or judge state.

Agents may inspect, edit, test, commit, and submit only through the shared cell
repository as their declared roles permit. They may use existing local tools,
but may not use the network, download or install anything, start detached work,
or edit task/workspace configuration, benchmark code or records, judge state,
ledgers, datasets, references, baselines, submission transport, or evaluation
harnesses. Workspace timeout, submission budget, correctness, authoritative
scoring, and real-token accounting are external.
