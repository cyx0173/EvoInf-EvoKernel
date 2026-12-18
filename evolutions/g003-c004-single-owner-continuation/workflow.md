# Single-owner continuation

Candidate 4 tests whether workflow complexity itself caused the two failed
generations. The frozen parent eventually reached the strongest authoritative
score using generic max-effort actors, while generation 1's gates/routes and
generation 2's curricula, cadences, maps, and validity join all stopped far
below it. This mutation removes coordination altogether:

```text
MODEL_1_incumbent_owner (MODEL_1/max, full actor turn)
            ^                              |
            +---- invocation exits --------+
```

The self-edge is not an empty control loop. Every traversal launches and waits
for a fresh max-effort MODEL_1 invocation that may inspect, edit, test, commit,
and submit through the shared cell repository. Exit status affects only the
bounded pause before the same declared edge is followed; it never creates a
retry branch or another process.

## Falsifiable token-efficiency hypothesis

The parent paid for two max-effort agents to repeatedly reacquire overlapping
context. Prior children paid additional tokens for classification, planning,
handoff interpretation, or workload schedules that did not approach the
parent's best. A single max-effort implementation owner should retain one
consistent optimization trajectory in repository state, avoid coordination
tokens, and spend every model turn on an end-to-end experiment.

The early prediction succeeds only if this workflow records a
correctness-passed authoritative `all_geomean > 6.37240578793014` before or at
`56,709,809` cumulative real agent tokens, strictly improving generation 2's
best score/token point. The primary prediction succeeds only if it records a
correctness-passed authoritative `all_geomean > 17.369495194615535` before
`467,345,199` cumulative real agent tokens. Reaching either token boundary
without its corresponding strict score improvement falsifies that prediction.
Scores and token snapshots come only from the external controller, never from
agent claims or cell-local benchmark results.

## Exact structural diff from the frozen parent

- Remove `MODEL_0_explorer` (`MODEL_0`, max, generic actor).
- Remove `MODEL_1_optimizer` (`MODEL_1`, max, generic actor).
- Add `MODEL_1_incumbent_owner` (`MODEL_1`, max, end-to-end actor) as the entry and
  sole node.
- Remove the unconditional edges `MODEL_0_explorer -> MODEL_1_optimizer` and
  `MODEL_1_optimizer -> MODEL_0_explorer`.
- Add one completion edge
  `MODEL_1_incumbent_owner -> MODEL_1_incumbent_owner`; every traversal invokes the
  full node and is therefore a real-work self-loop.
- Remove cross-model alternation, role handoffs, route gates, advisor artifacts,
  counter-controlled curricula, workload cadences, scheduled resets, and
  hypothesis joins. No lower-effort coordination call replaces them.
- Replace the parent's fixed five-second pause with three seconds after a zero
  exit and bounded 5/10/20/30-second pacing for consecutive nonzero exits.
- Add explicit single-child tracking and signal cleanup. Runtime prompt and
  transition records use fixed paths under `.runs/flow` and are overwritten.

## Execution and safety contract

`run.sh` directly compiles the one node and one edge. It uses the required
MODEL_1 CLI mapping at `max` effort, `.runs/MODEL_1` as `MODEL_1_HOME`, and optionally
loads `.runs/MODEL_0/provider.env`. At most one MODEL_1 process or one bounded
pause is active. `HUP`, `INT`, and `TERM` terminate the tracked child before the
runner exits.

The actor operates only through the shared cell repo. Intentional
implementation edits are confined to `solution/`; testing, committing, and
submission use only existing repository mechanisms. The prompt forbids network
downloads, detached processes, and changes to TASK.md, workspace configuration,
benchmarks, judge code or state, ledgers, datasets, references, baselines,
submission transport, and evaluation harnesses. Workspace timeout and judge
budget remain external.
