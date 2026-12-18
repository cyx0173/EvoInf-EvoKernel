# Cadenced map-build-reset workflow

Candidate 5 replaces the parent's generic max/max alternation with a fixed,
auditable eight-step map/build epoch followed by one reset invocation:

```text
MODEL_1_map(low, read-only) -> MODEL_1_build(max)
                              |
                              v
MODEL_0_map(low, read-only) -> MODEL_1_build(max)
                              |
                              v
MODEL_1_map(low, read-only) -> MODEL_1_build(max)
                              |
                              v
MODEL_0_map(low, read-only) -> MODEL_1_build(max)
                              |
                              v
                     MODEL_0_reset(max)
                              |
                              +--------> next epoch
```

The shell increments `builder_completions` after every completed
`MODEL_1_build`, including a failed invocation. Modulo four deterministically
selects the next edge: residues one and three route to `MODEL_0_map`, residue two
routes to `MODEL_1_map`, and residue zero routes to `MODEL_0_reset`. The reset always
returns to `MODEL_1_map`. This is a cadence controller, not a proxy judgment about
whether a kernel change was good.

Each low-effort mapper inspects the same shared repo but is told not to inspect
old workflow-map files. It emits a short map with `BOTTLENECK`, `CHANGE`,
`DISCRIMINATING_CHECK`, and `ROLLBACK_RISK` headings. The next MODEL_1/max builder
receives only the newly captured map, treats it as untrusted advice, and owns
implementation, testing, preservation of the best correct state, and justified
submission. MODEL_1 mapping emphasizes concrete implementation leverage; MODEL_0
mapping emphasizes architectural and workload-shape alternatives. The periodic
MODEL_0/max reset is an actor and can implement a deeper cross-model reframe.

## Falsifiable token-efficiency hypothesis

The frozen parent reached authoritative `all_geomean 17.369495194615535` at
`467345199` cumulative real agent tokens. Generation 1's early leader reached
`7.479704217303949` at `29557697` tokens but did not beat the parent's overall
best. The proposed mechanism is that one low-effort map before each MODEL_1/max
build will reduce expensive rediscovery, while one MODEL_0/max actor per four
builds will retain architectural diversity at one quarter of the parent's
MODEL_0/max cadence.

The primary hypothesis succeeds only if this workflow records a
correctness-passed authoritative `all_geomean > 17.369495194615535` before
cumulative real agent tokens exceed `467345199`. It is falsified otherwise.
The stronger early-efficiency prediction is
`all_geomean > 7.479704217303949` before `29557697` tokens; failure of that
secondary threshold refutes the claimed early advantage even if the primary
threshold is later met. All comparisons use external authoritative ledger and
real session-token snapshots, never model claims or cell-local benchmarks.

## Exact structural diff from the frozen parent

- Remove `MODEL_0_explorer` (`MODEL_0`, max, generic actor) and `MODEL_1_optimizer`
  (`MODEL_1`, max, generic actor).
- Add `MODEL_1_map` (`MODEL_1`, low, read-only advisor), `MODEL_0_map` (`MODEL_0`, low,
  read-only advisor), `MODEL_1_build` (`MODEL_1`, max, map executor), and
  `MODEL_0_reset` (`MODEL_0`, max, scheduled architecture actor).
- Change the entry from `MODEL_0_explorer` to `MODEL_1_map`.
- Remove unconditional edges `MODEL_0_explorer -> MODEL_1_optimizer` and
  `MODEL_1_optimizer -> MODEL_0_explorer`.
- Add unconditional-on-completion mapper-to-builder edges, three mutually
  exclusive modulo-four edges out of `MODEL_1_build`, and the completion edge
  `MODEL_0_reset -> MODEL_1_map`, exactly as listed in `graph.yaml`.
- Replace one MODEL_0/max call per MODEL_1/max call with one low-effort mapper per
  MODEL_1/max build, alternating the mapper model, plus one MODEL_0/max reset after
  every four completed builds.
- Replace the parent's fixed two-node alternation with an explicit state machine,
  a monotonic integer completion counter, fixed overwritten handoff files,
  serialized child execution, and bounded 5/10/20/40-second failure backoff.

Unlike every generation-1 proposal, this workflow does not hash `solution/`,
ask a model for a route ballot, or reserve a rescue node for a detected stall.
Its deep-diversity allocation is scheduled whether or not the preceding actor
changed files. That makes both the token allocation and the structural
hypothesis independently testable.

## Execution and safety contract

`run.sh` implements all four nodes and six edges literally. It overwrites one
current map and one output per role under `.runs/flow`, so cycles do not create
unbounded workflow artifacts. At most one child or backoff process is active.
Signals terminate that process. A failed invocation advances through its normal
completion edge after capped backoff, preventing empty retry loops.

Every prompt confines agents to the shared cell repository. Advisors are
read-only. Actors may edit `solution/`, use only existing local test and
submission commands, and submit only supported candidates. No node may download
from the network or edit TASK.md, workspace configuration, benchmarks, judge or
ledger files, datasets, references, submission transport, or evaluation
harnesses. Workspace timeout and judge budget are controlled externally.

## Code-generation strategy

The graph is compiled as a case-based shell state machine rather than an
implicit alternating loop. Node prompts and CLI mappings are separate explicit
functions; transition selection is a total case split over the current state
and `builder_completions % 4`. Fixed-path atomic output replacement carries the
latest map to the builder. This keeps graph-to-shell correspondence directly
auditable and makes every branch reproducible from the transition log.
