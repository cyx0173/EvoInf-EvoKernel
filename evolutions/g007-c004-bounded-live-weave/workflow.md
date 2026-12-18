# Bounded dual-writer live weave

The frozen parent serializes a fresh MODEL_0/max turn and a fresh MODEL_1/max turn.
This candidate instead starts two persistent shell workers once. One worker runs
fresh MODEL_0/high architecture turns serially; the other runs fresh MODEL_1/max
convergence turns serially. At most one invocation exists in each lane, so at
most two agent processes run at once.

Both lanes use the same live cell repository. This is intentional: MODEL_0 is not a
snapshot advisor, shadow, preflight probe, quarantined challenger, or candidate
producer waiting for promotion. It may edit and test the live solution. MODEL_1
may immediately observe and integrate those deltas and is the sole committer and
submitter. Each prompt requires a fresh inspection of Git status and current
source, re-reading immediately before writes, preservation of concurrent work,
and no reset or blind revert. There is no controller-selected winner and no
copied candidate state.

The shell owns only lifecycle control. `live_fork` creates exactly two workers.
Each lane self-edge means “reap the completed invocation, apply the declared
bounded pause, then execute another full fresh invocation”; it is not an empty
self-loop. A zero exit pauses for two seconds. Consecutive nonzero exits pause
for 5, 10, and then at most 20 seconds. Signals terminate both workers, and each
worker terminates and reaps its current model child.

## Falsifiable token-efficiency hypothesis

Serial handoffs leave one model idle and force each successor to rediscover
state after its predecessor exits. The live weave predicts that overlapping
independent reasoning with immediate visibility of source deltas will let
MODEL_1/max integrate more distinct high-value mechanisms per token, while
MODEL_0/high costs less than the parent's MODEL_0/max lane. The primary hypothesis is
that this flow records a correctness-passed authoritative
`all_geomean > 17.369495194615535` before cumulative real MODEL_0 and MODEL_1
session tokens reach `467345199`.

There is also a short-horizon prediction grounded in the prior frontier: it must
record authoritative `all_geomean > 7.71163654974875` before `60825682` real
agent tokens. Reaching either token boundary without its corresponding strict
score improvement falsifies that claim. Local benchmarks, process overlap,
commits, and controller receipts cannot satisfy either claim. Excessive
concurrent overwrites or repeated correctness failures are evidence against the
mechanism even if the process-control invariants hold.

## Exact structural diff from the frozen parent

- Change the entry from `MODEL_0_explorer` to controller node `live_fork`.
- Remove `MODEL_0_explorer` (`MODEL_0/max`, generic serial actor) and
  `MODEL_1_optimizer` (`MODEL_1/max`, generic serial actor).
- Add `MODEL_0_live_lane` (`MODEL_0/high`, concurrent live architecture actor) and
  `MODEL_1_live_lane` (`MODEL_1/max`, concurrent live convergence and sole-release
  actor).
- Remove serial edges `MODEL_0_explorer -> MODEL_1_optimizer` and
  `MODEL_1_optimizer -> MODEL_0_explorer`.
- Add two simultaneous one-time dispatch edges from `live_fork`, one to each
  lane, and one real-invocation self-edge per lane after observable process exit
  plus bounded pause.
- Replace one alternating foreground child with two fixed workers, each capped
  at one foreground model child. Reduce MODEL_0 effort from max to high; retain
  MODEL_1 max.

Unlike generation 5's concurrency, there is no immutable snapshot, read-only
shadow, next-epoch advice, completion-triggered refresh, or fork/join barrier.
Unlike generation 6, there is no race, cancellation, escrow, quarantine,
candidate copy, selector, or rollback. Routing does not inspect solution
fingerprints, benchmark/judge results, model text, elapsed service, validity,
votes, or counters. After the one-time fork the topology is two independent
real-work loops with a fixed process cap.

## Execution and safety contract

`run.sh` resolves the shared repository, runs every model from that repository,
and keeps controller artifacts under `.runs/flow`. It maps only MODEL_0 and
MODEL_1 with allowed efforts, exports `.runs/MODEL_1` as `MODEL_1_HOME`, and
optionally sources `.runs/MODEL_0/provider.env`. Prompts prohibit network use,
downloads, package installation, detached processes, and edits to task,
benchmark, judge, ledger, dataset, baseline, submission transport, workspace,
or harness files. The workflow does not read or write authoritative judge state
and does not alter external timeout or submission budgets.

Concurrency is the experimental variable and the main risk. There is no claim
that a clean process exit proves correctness or quality; only the authoritative
ledger and real session-token accounting can evaluate the hypothesis.
