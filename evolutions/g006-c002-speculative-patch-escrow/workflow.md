# Speculative patch escrow

This candidate isolates cross-model exploration from incumbent ownership while
still transferring executable work:

```text
escrow_open (controller: copy clean incumbent)
        |
        v
MODEL_0_speculative_builder (MODEL_0/high: edit + test, never submit)
        |
        v
escrow_publish_restore (controller: export candidate, restore incumbent)
        |
        v
MODEL_1_patch_integrator (MODEL_1/max: integrate from clean state, sole submitter)
        |
        +-------------------------------> next escrow
```

MODEL_0 works in the actual shared cell repo, not an isolated worktree. Its turn is
transactional: before the invocation, the controller copies `solution/` into a
fixed incumbent escrow; afterward, it copies the resulting `solution/` into a
fixed candidate escrow, emits a binary-capable concrete diff and a small
manifest, and restores the incumbent. MODEL_1 therefore begins from the exact
pre-MODEL_0 source while being able to inspect and selectively adopt the concrete
alternative. MODEL_0 cannot commit or submit; MODEL_1 owns integration, preservation,
commits, and judge use.

The edge sequence is unconditional and shell-observable. Agent prose, solution
quality, local scores, authoritative scores, elapsed time, ballots, and file
churn never choose a route. A nonzero MODEL_0 exit still publishes its partial
candidate and takes the same restore edge. Both models are fresh invocations;
there is no context resume or text relay. All controller files are fixed and
overwritten each epoch, and at most one agent or bounded-pause process exists.

## Falsifiable token-efficiency hypothesis

The best generation-5 child reached authoritative `all_geomean
7.71163654974875` at `60,825,682` real agent tokens, while the frozen parent
eventually reached `17.369495194615535` at `467,345,199` tokens. Direct shared
state handoffs let a risky MODEL_0 experiment overwrite the incumbent before MODEL_1
can distinguish reusable code from collateral changes. Exact patch escrow
should let MODEL_0/high explore more aggressively, let MODEL_1/max reuse executable
work without spending a turn reconstructing it from prose, and eliminate MODEL_1
cleanup of rejected speculative state.

The early claim succeeds only if this flow records a correctness-passed
authoritative `all_geomean > 7.71163654974875` before cumulative real MODEL_0 and
MODEL_1 tokens exceed `60,825,682`. The parent-level claim succeeds only if it
records `all_geomean > 17.369495194615535` before `467,345,199` cumulative real
tokens. Reaching either token boundary without its strict score improvement
falsifies the corresponding claim. Escrow diffs and local measurements are
workflow context only and cannot satisfy either claim.

The mechanism also has a directly auditable invariant: before every MODEL_1
invocation, the restored live `solution/` digest must exactly equal the digest
recorded at `escrow_open`. Any mismatch is a controller failure, not an
optimization outcome, and the runner exits instead of silently continuing.

## Exact structural diff from the frozen parent

- Change the entry from `MODEL_0_explorer` to the controller `escrow_open`.
- Remove `MODEL_0_explorer` (`MODEL_0`, max, generic live actor) and
  `MODEL_1_optimizer` (`MODEL_1`, max, generic continuation actor).
- Add `escrow_open` and `escrow_publish_restore` controller nodes, neither of
  which launches a model.
- Add `MODEL_0_speculative_builder` (`MODEL_0`, high), a no-commit/no-submit actor
  whose live-repo edits are always exported and rolled back before handoff.
- Add `MODEL_1_patch_integrator` (`MODEL_1`, max), the only actor allowed to retain
  integration changes, commit, or submit.
- Remove the two direct alternating handoff edges. Add the four-edge ring
  `escrow_open -> MODEL_0_speculative_builder -> escrow_publish_restore ->
  MODEL_1_patch_integrator -> escrow_open`.
- Replace direct mutation inheritance with an exact source escrow: one incumbent
  copy, one MODEL_0 candidate copy, one binary-capable diff, one digest-checked
  restore, and one manifest, all at fixed overwritten paths.
- Replace fixed five-second sleeps with two-second successful pacing and capped
  5/10/20-second failure backoff. Execution remains serialized and
  signal-cleaned; total timeout and submission budget stay external.

## Why this is materially distinct

This is not a generation-1 change/stall gate or ballot route, a generation-2
curriculum/cadence/plan join, a generation-3 score ratchet/router/continuation
or two-candidate duel, a generation-4 allocator/handshake/quorum/debt funnel, or
a generation-5 snapshot lookahead/completion shadow/text relay/persistent
context braid. It transfers one current-epoch concrete implementation in one
direction under mandatory rollback. No evidence class selects a role, no
candidate competes with another candidate, no advisor overlaps a live actor,
and no conversation state is resumed.

## Execution and safety contract

`run.sh` resolves the actual shared Git repo, validates that `solution/` is a
real directory, and invokes every actor from that repo. Agents may inspect the
repo and use only its existing test, profiling, commit, and submission tools as
their declared role permits. Intentional implementation edits are confined to
`solution/`. They may not download, install, create detached processes, or edit
TASK.md, repository instructions, workflow/workspace configuration, benchmark
code or generated records, judge code or state, ledgers, datasets, references,
baselines, submission transport, or evaluation harnesses. Normal repository
benchmark commands may append their own ordinary local records; the controller
neither reads nor writes those records.
