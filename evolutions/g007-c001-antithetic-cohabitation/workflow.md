# Antithetic cohabitation and causal collapse

This workflow tests a control hypothesis absent from the frozen parent and all
six earlier generations: alternative mechanisms coexist temporarily in one
live solution and are resolved by causal synthesis inside the next full actor
turn.

```text
pair_open (zero-token receipt; no copy)
  -> MODEL_0/high: place incumbent mechanism and one assumption-inversion
                together in the live solution; test both; no submit
  -> MODEL_1/max: reproduce the contrast, synthesize, delete scaffolding,
                deeply optimize, and solely own release
  -> pair_close (zero-token receipt and bounded pacing)
  -> pair_open
```

The temporary alternatives are not separate candidates. There is no copied
tree, worktree, archive, rollback point, delayed mailbox, or promotion step.
MODEL_0 must keep both mechanisms inside the one repository-valid `solution/`
tree, for example behind an ordinary safe source-level dispatch or toggle, and
must leave the best observed correct behavior as the default. MODEL_1 sees the
actual executable contrast, repeats the discriminating checks, retains any
causally useful mechanism, and removes temporary controls or dead paths before
considering submission.

Every edge is unconditional after a directly observable completion. Model
output, solution churn, local scores, elapsed time, service share, history,
ballots, schema validity, and authoritative feedback never select a role. Only
one agent process runs at a time. Fixed controller receipts record a pair
number, process statuses, and solution digests for audit; they are not semantic
handoffs and are overwritten each pair.

## Falsifiable token-efficiency hypothesis

The frozen parent reached authoritative `all_geomean 17.369495194615535` only
at `467345199` real agent tokens. The best prior early trajectory reached
`7.71163654974875` at `60825682` tokens, while generation 6's only valid child
reached `4.9017729666578775` at `35184373` tokens. Repeated generic turns tend
to either preserve an incumbent without a controlled counterexample or replace
it wholesale and force the next model to reconstruct why performance changed.

Requiring MODEL_0/high to construct one in-place antithetic control/treatment pair
should expose which assumption actually matters, while the immediately
following MODEL_1/max turn can collapse that evidence into a clean incumbent
without coordination agents or candidate-management machinery. Reducing MODEL_0
from max to high also makes each pair cheaper than the parent's max/max pair.

The hypothesis makes three strict, externally testable predictions:

- authoritative correctness-passed `all_geomean > 4.9017729666578775` before
  `35184373` cumulative real agent tokens;
- authoritative correctness-passed `all_geomean > 7.71163654974875` before
  `60825682` cumulative real agent tokens; and
- authoritative correctness-passed `all_geomean > 17.369495194615535` before
  `467345199` cumulative real agent tokens.

Reaching any token boundary without its corresponding strict score improvement
falsifies that prediction. The mechanism prediction is also falsified if the
first three completed MODEL_1 turns do not each leave one canonical solution with
temporary pair toggles and dead alternative paths removed. Only the external
authoritative ledger and real MODEL_0/MODEL_1 session accounting establish scores
and token points; controller receipts and local measurements do not.

## Exact structural diff from the frozen parent

- Change the entry from `MODEL_0_explorer` to zero-token controller `pair_open`.
- Remove generic `MODEL_0_explorer` (`MODEL_0/max`) and generic `MODEL_1_optimizer`
  (`MODEL_1/max`).
- Add `MODEL_0_antithetic_builder` (`MODEL_0/high`), an in-place paired-mechanism
  actor without commit or submission authority.
- Add `MODEL_1_causal_collapse` (`MODEL_1/max`), the causal synthesis, cleanup,
  convergence, commit, and sole-submission owner.
- Add controller nodes `pair_open` and `pair_close`; neither invokes a model,
  copies/restores candidates, reads evaluation evidence, or chooses a route.
- Remove the parent's two direct generic process-exit edges. Add the four-edge
  ring `pair_open -> MODEL_0_antithetic_builder -> MODEL_1_causal_collapse ->
  pair_close -> pair_open`.
- Reduce recurrent MODEL_0 effort from max to high, retain MODEL_1 max, and replace
  generic alternating goals with an explicit antithetic-build/causal-collapse
  contract.
- Replace fixed five-second sleeps with two seconds after a fully successful
  pair and capped `5/10/20`-second pacing after pairs containing a process
  failure. Pair and transition state use fixed overwrite-only files.

This is not a generation-1 gate or route; no observation chooses between
agents. It is not a generation-2 workload curriculum, pass quota, cadence, or
validity join; there are no workload phases, repeated refiners, or proposal
schemas. It is not a generation-3 ratchet, router, continuation, or checkpoint
duel; no score, history, sole-model loop, or competing checkpoint exists. It is
not a generation-4 queue, handshake, elapsed allocator, quorum, or verification
debt classifier. It is not a generation-5 snapshot, completion pipeline,
semantic relay, or resumed-session braid. It is not a generation-6 quarantine,
escrow, content-addressed sampler, preflight race, or failure-atomic wrapper.
The defining mutation is temporary *within-solution cohabitation* followed by
mandatory causal collapse, without controller selection or preservation of a
second candidate.

## Execution and safety contract

`run.sh` resolves the one shared cell repository and launches every actor from
it. Agents may inspect the repository and may edit/test only through its
existing local mechanisms; intentional implementation edits stay under paths
allowed by `TASK.md` and repository instructions. MODEL_0 cannot commit or submit.
MODEL_1 may commit or submit only a measured, correctness-supported candidate
through the existing repository path.

The runner and prompts prohibit network downloads, installs, detached work,
and manual edits to task or agent instructions, workflow/workspace
configuration, benchmark or judge code/state/records, ledgers, datasets,
references, baselines, submission transport, and evaluation harnesses. Normal
repository-provided tests may create only their ordinary local evidence. The
runner never reads benchmark, judge, or ledger files and never changes external
timeout or submission budgets.
