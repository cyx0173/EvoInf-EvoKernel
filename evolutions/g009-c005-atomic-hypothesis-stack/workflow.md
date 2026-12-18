# Atomic hypothesis stack

`lite-g009-c005-atomic-hypothesis-stack` turns Git history into a lossless,
causal handoff between two fresh agents operating on the same live repository:

```text
epoch_open (shell; record start HEAD/status)
        |
        v
MODEL_0_stacksmith (high; implement/test 2-3 separable commits; no submit)
        |
        v
stack_receipt (shell; observe bounded descendant commit span)
        |
        v
MODEL_1_stack_curator (max; curate/extend/test; sole submitter)
        |
        v
epoch_close (shell; receipt and bounded pacing) --------> repeat
```

MODEL_0 works directly on the incumbent rather than on a snapshot, escrow,
worktree, patch, or shadow candidate. Its job is to batch multiple coherent
mechanistic steps while one model still holds the relevant context. Each useful
step is tested proportionately and committed separately, giving MODEL_1 concrete
causal boundaries. MODEL_1 then inspects the live commit stack and can retain,
rework, or safely revert individual mechanisms before continuing optimization.
Only MODEL_1 may submit.

The stack receipt is observational. It records the pre/post HEADs, whether the
post HEAD descends from the pre HEAD, a bounded commit list, and dirty-entry
counts. None of those fields gates the next role or effort. A failed, empty,
non-descendant, or dirty MODEL_0 turn still goes to the same MODEL_1/max curator,
which repairs the live state using ordinary repository work.

## Falsifiable token-efficiency hypothesis

The frozen parent repeatedly hands an undifferentiated working tree between two
max-effort agents. A later agent must infer which parts of a compound delta are
causal, expend tokens reconstructing abandoned experiments, and often repair or
retest the whole bundle. One high-effort MODEL_0 context that produces an atomic
hypothesis stack should amortize repository reacquisition across multiple
experiments. One max-effort MODEL_1 context can then audit those mechanisms at
native commit boundaries and spend its deep-reasoning tokens only on the useful
causal subset. MODEL_0/high plus MODEL_1/max also costs less per epoch than the
parent's max/max pair.

The early claim is a correctness-passed authoritative `all_geomean` strictly
greater than `4.584298126543323` before `36761995` cumulative real agent tokens.
The middle claim is strictly greater than `7.71163654974875` before `60825682`
tokens. The primary claim is strictly greater than the frozen parent's
`17.369495194615535` before `467345199` tokens. Reaching a stated token boundary
without its strict score improvement falsifies that claim. Only the external
authoritative ledger and real MODEL_0/MODEL_1 session accounting can satisfy a
score claim.

The mechanism prediction is that at least three of the first four completed
MODEL_0 visits leave a descendant stack containing at least two new commits, and
that at least six new descendant commits are observed across those four visits.
Failure of either condition falsifies the batching mechanism even if a later
score improves. Receipts, commit messages, local tests, and agent claims do not
satisfy the score claims.

This hypothesis is deliberately distinct from generation 8's source-surface
thermostat, subtract/rebuild rings, deadline turnstiles, write-ahead intent, and
coherence admission valve. The controller never thresholds source size,
regularizes or restores source, limits a work quantum, predeclares paths, or
routes on commit cleanliness or ancestry. It is also not any generation 1-7
gate, curriculum, quota loop, score/novelty router, queue, reviewer ballot,
candidate duel, snapshot pipeline, asynchronous shadow, semantic relay, resumed
session, race, escrow, rollback, concurrent weave, submission baton, or lease.
The new search operator is within-turn causal batching followed by commit-level
curation, with a fixed branch-free topology.

## Exact structural diff from the frozen parent

- Change the entry from `MODEL_0_explorer` to shell-only `epoch_open`.
- Remove `MODEL_0_explorer` (`MODEL_0`, max, generic actor) and `MODEL_1_optimizer`
  (`MODEL_1`, max, generic actor).
- Add `MODEL_0_stacksmith` (`MODEL_0`, high, direct implementation actor, ordinary
  atomic commits, no submission) and `MODEL_1_stack_curator` (`MODEL_1`, max,
  causal-stack curator and sole submitter).
- Add shell-only `epoch_open`, `stack_receipt`, and `epoch_close`; they launch no
  model and never mutate, copy, restore, admit, reject, or select source.
- Remove parent edges `MODEL_0_explorer -> MODEL_1_optimizer` and
  `MODEL_1_optimizer -> MODEL_0_explorer`.
- Add the five-edge ring `epoch_open -> MODEL_0_stacksmith -> stack_receipt ->
  MODEL_1_stack_curator -> epoch_close -> epoch_open`.
- Reduce recurrent MODEL_0 effort from max to high; retain MODEL_1 at max.
- Replace undifferentiated process-exit handoff with an observational bounded Git
  stack receipt. The receipt controls no edge.
- Add fixed overwrite-only epoch, prompt, output, receipt, and transition files;
  one tracked model child; signal cleanup; two-second all-success pacing; and
  capped `5/10/20`-second failure backoff.

## Runtime and safety contract

The runner resolves the shared Git repository and executes every model from it.
Controller artifacts live only under `.runs/flow`. The controller reads only
Git metadata needed for receipts and `TASK.md` needed for prompts. It does not
read or edit benchmark records, judge state, ledgers, harnesses, datasets,
references, baselines, submission transport, or workspace control.

Agents may edit, test, and commit only through the shared cell repository as
their roles allow. They may use existing local repository tools, but may not
use the network, download or install anything, start detached work, or edit
task/workspace configuration, benchmark or judge machinery/state, ledgers,
datasets, references, baselines, submission transport, or evaluation harnesses.
Workspace timeout, judge budget, correctness, scoring, early stop, and token
accounting are external.
