# Service-time fair-queue workflow

This candidate replaces call-count alternation with a work-conserving scheduler
over two full optimization lanes:

```text
                         MODEL_0 has less cumulative service
                    +---------------------------------------+
                    |                                       v
MODEL_1_deep_lane (max)                              MODEL_0_counterfactual_lane (high)
        ^   |                                               |   ^
        |   +-- MODEL_1 still has less service -------------+   |
        |                                                       |
        +----- MODEL_1 has less-or-equal service ---------------+
                    MODEL_0 still has less service -> self-edge
```

After every foreground invocation, the shell adds that invocation's integer
elapsed seconds to the corresponding lane's cumulative service. It then runs
the lane with the smaller total. From either node, equality hands control to the
other lane. Consequently, both self-edges are real fresh agent invocations and
the four edge conditions form two exact complementary partitions. Exit status
does not choose a role; it changes only a bounded `2/5/10/20`-second pause.

The scheduler never reads `benchmark.csv`, judge feedback, ledgers, solution
fingerprints, model ballots, proposal schemas, or historical best scores. It
does not checkpoint or restore candidate source. Its feedback variable is only
resource consumption, which keeps control independent of noisy local quality
proxies and of the g003-c006 cell-root benchmark-path defect.

## Falsifiable token-efficiency hypothesis

The frozen parent alternates one MODEL_0/max call and one MODEL_1/max call regardless
of how long either fresh session consumes the worker. Prior children reduced
tokens early but spent coordination turns or routed on noisy quality proxies;
none exceeded the parent's `all_geomean=17.369495194615535` at `467345199` real
agent tokens. A least-served scheduler should give additional turns to the lane
that completes bounded work more cheaply, retain max-effort MODEL_1 convergence,
and preserve cross-model counterfactual search at MODEL_0/high without imposing a
fixed call ratio.

The early prediction is a correctness-passed authoritative
`all_geomean > 7.479704217303949` before `29557697` cumulative real agent tokens,
strictly improving generation 1's best score/token point. The primary prediction
is a correctness-passed authoritative
`all_geomean > 17.369495194615535` before `467345199` cumulative real agent
tokens. Reaching either token boundary without its strict score improvement
falsifies that corresponding claim. Scores and real tokens come only from the
external authoritative ledger and session accounting; foreground seconds are a
scheduling signal, not evaluation evidence.

## Exact structural diff from the frozen parent

- Replace entry `MODEL_0_explorer` with `MODEL_1_deep_lane`.
- Remove `MODEL_0_explorer` (`MODEL_0/max`, generic actor) and add
  `MODEL_0_counterfactual_lane` (`MODEL_0/high`, counterfactual full actor).
- Replace `MODEL_1_optimizer` (`MODEL_1/max`, generic continuation) with
  `MODEL_1_deep_lane` (`MODEL_1/max`, deep convergence full actor).
- Remove unconditional edges `MODEL_0_explorer -> MODEL_1_optimizer` and
  `MODEL_1_optimizer -> MODEL_0_explorer`.
- Add four cumulative-service edges: each node hands off when the other lane's
  total is less than or equal to its own, and takes a real-work self-edge when
  its own total remains strictly lower.
- Replace fixed one-call-per-model alternation with least-cumulative-service
  dispatch, fixed atomically replaced service counters, tie-to-other handling,
  serialized execution, and bounded status-aware pacing.
- Reduce recurrent MODEL_0 effort from `max` to `high`; retain MODEL_1 at `max`.

This graph is not a generation-1 content/stall/ballot gate: file changes,
process success, and agent text never select an edge. It is not a generation-2
curriculum, cadence, quota, or validity join: no phase index, modulo counter,
fixed role frequency, or paired artifact exists. It is not a generation-3
frontier/evidence/imbalance router, tabu list, single-owner continuation, or
checkpoint duel: it reads no quality evidence or candidate history and both
models can receive consecutive real-work turns.

## Execution and safety contract

`run.sh` resolves the shared repository as `repo/` beneath the cell root, with a
validated current-repository fallback for direct execution, and launches every
agent with that repository as its working directory. It validates `TASK.md`
before starting and creates controller files only under the cell's `.runs/`.
There is no local benchmark reader; in particular, the runner never assumes a
cell-root `benchmark.csv`.

Only one foreground agent or bounded pause exists at a time. Signals terminate
the tracked process. Prompts require all inspection, edits, tests, commits, and
submissions to occur through the shared repo using existing mechanisms; forbid
network downloads and detached processes; and forbid edits to task or agent
instructions, workflow/workspace configuration, benchmark records or code,
judge code or state, ledgers, datasets, references, baselines, submission
transport, and evaluation harnesses. Workspace timeout, judge budget,
authoritative evaluation, and token accounting remain external.
