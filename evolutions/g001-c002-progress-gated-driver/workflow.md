# Progress-gated MODEL_1 driver with MODEL_0 pivots

This candidate replaces unconditional max-effort alternation with a deterministic
state machine. MODEL_1/max owns the main optimization trajectory. A successful
driver pass that changes `solution/` is followed by a fresh MODEL_1/low gate for
cheap correctness review, focused repair, and evidence-based submission. A
successful driver pass that does not change `solution/` invokes MODEL_0/high to
force a different search direction. All agents work sequentially in the same
cell repo.

## Falsifiable token-efficiency hypothesis

The frozen parent spent a max-effort MODEL_0 session after every max-effort MODEL_1
session and first reached its best authoritative `all_geomean` of
`17.369495194615535` at `467345199` cumulative real agent tokens. Productive
MODEL_1 passes should need verification more often than wholesale cross-model
exploration. Replacing the unconditional MODEL_0/max half-cycle with MODEL_1/low
verification, and reserving MODEL_0/high for an observable stall, should preserve
deep optimization while spending fewer tokens on redundant rediscovery.

The hypothesis succeeds only if this child obtains an authoritative,
correctness-passed `all_geomean > 17.369495194615535` before consuming
`467345199` cumulative real MODEL_0/MODEL_1 session tokens. It is falsified if the
child reaches that token count without exceeding the score, or if its
authoritative submissions are dominated by the frozen parent frontier at the
same token snapshots.

## Exact structural diff from the frozen parent

- Change the entry from `MODEL_0_explorer` to `MODEL_1_driver`.
- Remove `MODEL_0_explorer` (`MODEL_0`, max) and `MODEL_1_optimizer` (`MODEL_1`, max).
- Add `MODEL_1_driver` (`MODEL_1`, max), `MODEL_1_gate` (`MODEL_1`, low), and
  `MODEL_0_pivot` (`MODEL_0`, high).
- Replace the parent's two unconditional handoff edges with ten conditioned
  edges: four out of `MODEL_1_driver`, three out of `MODEL_1_gate`, and three out of
  `MODEL_0_pivot`, exactly as enumerated in `graph.yaml`.
- Add a content-hash branch after `MODEL_1_driver`: exit zero plus a changed
  `solution/` digest selects `MODEL_1_gate`; exit zero plus an unchanged digest
  selects `MODEL_0_pivot`.
- Add exit-status recovery to every node. Failures one and two rerun the full
  node after 5- and 10-second delays; failure three waits 20 seconds and takes
  the node's declared fallback edge. Counters then reset.
- Replace the parent's fixed five-second infinite alternation with sequential
  state dispatch, a five-second successful-transition pause, bounded failure
  backoff, and signal-aware child cleanup. The outer workspace still owns the
  total wall-clock and judge budgets.

The self-edges are executable retries of complete agent sessions, not empty
spins. At most one child process exists at a time, and all failure streaks leave
their retry self-edge after the third consecutive failure.

## Deterministic branch observations

`run.sh` computes `solution_digest_before` and `solution_digest_after` by sorting
all regular paths under `solution/`, hashing each file, and hashing that stream.
The sentinel `solution-absent` is used if the directory does not exist. The only
other branch inputs are the direct CLI exit status and integer consecutive
failure counter for the current node. No model text is parsed to choose an edge.

## Agent and repository boundaries

The prompts require intentional source edits to remain in `solution/`; agents
may inspect the repo and may test, commit, and submit only with the commands and
transport already present in the shared cell repo. They are explicitly barred
from network downloads and from editing `TASK.md`, benchmarks, datasets,
harnesses, judge files, submission transport, or workspace configuration.
`run.sh` creates runtime state only below `.runs/`, uses `.runs/MODEL_1` as
`MODEL_1_HOME`, and optionally sources `.runs/MODEL_0/provider.env`.

## Mutation and code-generation provenance

The online mutation designer and code generator were `MODEL_1` at
high reasoning effort. The operative prompt is the latest user request received
on standard input, recorded as `stdin://user/latest` in
`mutation.json`; no separate prompt file is created because the proposal is
restricted to the five requested artifacts.
