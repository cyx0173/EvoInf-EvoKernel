# Calibration-surprise ownership loop

The frozen parent pays for a fresh MODEL_0/max turn after every MODEL_1/max turn,
whether the incumbent is making predictable progress or has actually exposed a
blind spot. This candidate makes cross-model handoff contingent on empirical
prediction error instead.

MODEL_1/max is the live incumbent owner and the only committer and submitter. On
every visit it performs one focused implementation, test, and possible release
turn. Its captured output must end with exactly one machine-readable prediction
for the certificate class of its *next* MODEL_1 visit:

```text
NEXT_EXPECTATION=COMPLETE
```

or `NEXT_EXPECTATION=INCOMPLETE`. The prediction is made after the current work
but before the future visit, so it cannot be rewritten after that future
outcome is known. The controller carries only this two-valued marker forward;
it does not relay MODEL_1 prose.

For each MODEL_1 visit, the shell records the pre-visit line count of the normal
repository `benchmark.csv` and classifies only relevant rows appended during
that visit. A complete positive fast/full certificate is `COMPLETE`; relevant
rows without one are `INCOMPLETE`; no readable relevant appended row is
`ABSENT`. It never compares speedup values. The calibrated fast path requires a
zero MODEL_1 exit, exactly one valid new forecast, and either a bootstrap prior of
`NONE` or an exact match between the prior forecast and the observed class.
Every other outcome is the closed complement.

The calibrated edge immediately returns to a fresh MODEL_1/max turn. The
complement invokes one MODEL_0/high surprise rebaser with the fixed
prediction-versus-observation receipt. MODEL_0 inspects the concrete live state,
corrects the assumption that failed, and implements and tests one architectural
discontinuity, but does not commit or submit. A shell reset then invalidates the
stale forecast and gives MODEL_1 an uncalibrated bootstrap turn. No agent session
is resumed, no candidate is copied or restored, and only one model process runs
at a time.

## Falsifiable token-efficiency hypothesis

Repeated accurate predictions are evidence that the incumbent owner's current
mental model is adequate, so mandatory cross-model reacquisition is wasteful.
Prediction error is a sharper trigger for complementary reasoning than file
change, local score direction, process duration, or a fixed cadence. Keeping
MODEL_1/max on calibrated exploitation runs while spending MODEL_0/high only on
surprises should increase useful deep-owner turns per real token without losing
architectural discontinuities when the model is wrong.

The short-horizon prediction is a correctness-passed authoritative
`all_geomean > 7.71163654974875` before cumulative real MODEL_0 and MODEL_1 session
tokens reach `60825682`. A stronger intermediate prediction is authoritative
`all_geomean > 12.45166750624678` before `102447076` tokens. The primary claim
is authoritative `all_geomean > 17.369495194615535` before `467345199` real
agent tokens. Reaching any token boundary without its corresponding strict
improvement falsifies that claim. The routing mechanism is independently
falsified if fewer than three of the first six non-bootstrap MODEL_1 visits take
the calibrated fast path. Controller receipts, forecasts, local benchmarks,
commits, and model claims cannot satisfy an authoritative score claim.

## Exact structural diff from the frozen parent

- Change the entry from `MODEL_0_explorer` to `MODEL_1_predictive_owner`.
- Remove `MODEL_0_explorer` (`MODEL_0/max`, generic actor) and `MODEL_1_optimizer`
  (`MODEL_1/max`, generic actor).
- Add `MODEL_1_predictive_owner` (`MODEL_1/max`, predictive incumbent actor and sole
  commit/submission owner).
- Add `MODEL_0_surprise_rebaser` (`MODEL_0/high`, surprise-only architecture actor
  without commit or submission authority).
- Add shell controller nodes `calibration_gate` and `forecast_reset`.
- Remove unconditional edges `MODEL_0_explorer -> MODEL_1_optimizer` and
  `MODEL_1_optimizer -> MODEL_0_explorer`.
- Add `MODEL_1_predictive_owner -> calibration_gate`, the total calibrated versus
  surprise split from the gate, `MODEL_0_surprise_rebaser -> forecast_reset`, and
  `forecast_reset -> MODEL_1_predictive_owner`.
- Reduce MODEL_0 from max effort on every half-cycle to high effort only on the
  deterministic calibration complement. Retain MODEL_1/max, but permit consecutive
  fresh MODEL_1 turns only through the empirical calibration predicate.
- Replace the parent's fixed five-second alternation with one tracked child,
  two-second healthy pacing, and capped 5/10/20-second process-failure backoff.

This is not a generation 1 change/stall gate: source fingerprints never select
an edge. It is not a generation 2 curriculum, quota, roadmap, or hypothesis
join. It is not a generation 3 score/evidence ratchet, novelty memory, imbalance
router, single owner without complement, or candidate duel. It is not a
generation 4 result-quality funnel: `COMPLETE` is not inherently the fast path;
an expected `INCOMPLETE` observation is calibrated, while an unexpected
`COMPLETE` observation is a surprise. It does not use generation 5 concurrency,
semantic relays, or resumed sessions; generation 6 copies, races, sampling, or
rollback; generation 7 cohabitation, token pressure, live weaving, interrupts,
submission boundaries, or leases; or generation 8 source pressure, subtraction,
deadlines, path intent, or commit coherence. It also does not use generation 9
lineage recombination, representation forging, successor release, counterexample
compilation, or atomic hypothesis stacks.

## Execution and safety contract

`run.sh` resolves the cell's shared Git repository and runs every model there.
It uses only MODEL_0 and MODEL_1 with the exact allowed command templates,
exports the cell's `.runs/MODEL_1` as `MODEL_1_HOME`, and optionally sources
`.runs/MODEL_0/provider.env`. Fixed controller prompts, outputs, forecasts, and
receipts are overwritten beneath `.runs/flow`; they do not grow per epoch.

The controller reads `TASK.md` and read-only local benchmark evidence. It never
writes the benchmark, judge, ledger, harness, task, dataset, reference,
submission transport, or workspace controls. Agent prompts prohibit network
use, downloads, package installation, detached work, and manual edits to those
same protected artifacts. Agents edit, test, commit, and submit only through
the shared cell repo and its existing sanctioned mechanisms. Workspace timeout,
judge budget, authoritative evaluation, and token accounting remain external.
