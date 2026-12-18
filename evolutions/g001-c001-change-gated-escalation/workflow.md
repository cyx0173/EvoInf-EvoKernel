# Change-gated effort escalation

This candidate replaces the parent's unconditional `MODEL_0(max) → MODEL_1(max)`
loop with a staged loop that buys expensive reasoning only after the shared
solution materially changes:

```text
capture solution fingerprint
          |
          v
MODEL_0_scout(low) --> MODEL_1_builder(high)
                         | unchanged solution
                         +----------------------> MODEL_0_scout(low)
                         |
                         | changed solution
                         v
                MODEL_1_verify_submit(max)
                         |
                         +----------------------> MODEL_0_scout(low)
```

The branch is shell-computed rather than agent-decided. It compares SHA-256
fingerprints over Git-versioned and unignored files under `solution/`, captured
before scouting and after building. Agent exit failures do not create an
unbounded retry path: each node gets three total attempts with 5- and 10-second
backoff, then follows its declared outgoing edge. Calls are sequential, and the
signal trap terminates the one tracked child.

## Falsifiable hypothesis

Specializing a cheap MODEL_0 pass for hypothesis generation, a high-effort MODEL_1
pass for implementation, and a conditionally invoked max-effort MODEL_1 pass for
verification will avoid spending max-effort tokens on unchanged or abandoned
cycles while concentrating the strongest reasoning on real candidate deltas.
The hypothesis succeeds if this flow obtains an authoritative
`all_geomean > 17.369495194615535` before cumulative real agent tokens exceed
`467345199`, the frozen parent's best frontier point. It is falsified if it
fails to beat that score within that token budget, or if its submissions are
repeatedly dominated under the Lite controller's strict parent-frontier rule.

## Exact structural diff from the frozen parent

- Replace `MODEL_0_explorer` (`MODEL_0`, max, generic explorer/implementer) with
  `MODEL_0_scout` (`MODEL_0`, low, one-hypothesis rapid experiment role).
- Replace `MODEL_1_optimizer` (`MODEL_1`, max, generic continuation) with
  `MODEL_1_builder` (`MODEL_1`, high, implementation and measurement role).
- Add `MODEL_1_verify_submit` (`MODEL_1`, max) as a verifier/closer reached only
  after a material `solution/` content change.
- Remove unconditional edges `MODEL_0_explorer → MODEL_1_optimizer` and
  `MODEL_1_optimizer → MODEL_0_explorer`.
- Add unconditional `MODEL_0_scout → MODEL_1_builder`, mutually exclusive
  fingerprint-conditioned edges from `MODEL_1_builder` to either
  `MODEL_1_verify_submit` or `MODEL_0_scout`, and unconditional
  `MODEL_1_verify_submit → MODEL_0_scout`.
- Replace the parent's fixed five-second sleeps and unlimited failed cycles
  with per-node bounded retries using 5- and 10-second backoff. The outer graph
  remains cyclic only because the workspace timeout and Lite controller own the
  experiment budget.

All actors receive `TASK.md` plus node-specific instructions. They may edit,
test, and submit only from the shared cell repo, must confine implementation
changes to `solution/`, must use prescribed repository commands, must not use
network downloads or detached processes, and must not edit task, benchmark,
judge, dataset, ledger, or harness files.
