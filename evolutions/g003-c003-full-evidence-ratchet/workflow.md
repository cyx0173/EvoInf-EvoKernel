# Full-evidence ratchet

Candidate 3 replaces unconditional MODEL_0/max and MODEL_1/max alternation with a
measured outcome controller:

```text
                         new clean, complete full result
                         with geomean > prior local best
                                      |
                                      v
MODEL_1_trial (high) --------------> MODEL_0_release_audit (high)
       |                                      |
       | deterministic complement             |
       v                                      |
MODEL_0_profile_reframe (max)                 |
       |                                      |
       +-------------------> MODEL_1_trial <---+
```

Before `MODEL_1_trial`, the shell records the current `benchmark.csv` line count
and the best valid full-benchmark geomean seen so far. After the node exits, it
examines only rows appended by that invocation. The release edge requires all
of the following observable facts: zero process exit, `mode=full`,
`git_dirty=False`, a positive and equal `workloads_passed` and
`workloads_total`, and `geomean_speedup` strictly above the prior ratchet. The
other edge is the exact complement. The local benchmark is advisory and never
reported as authoritative; it only decides which workflow node runs next.

The trial node owns one coherent implementation experiment and does not submit.
A newly measured ratchet invokes a focused MODEL_0/high audit that protects the
candidate, checks weak workload regimes, and owns selective submission. A trial
without such evidence invokes MODEL_0/max to use existing NCU/IKET evidence or run
repository-provided profiling, challenge the failed direction, and leave a
different concrete experiment for MODEL_1 to measure. After either MODEL_0 node, the
controller refreshes its local best from all valid full rows and starts another
trial.

## Falsifiable token-efficiency hypothesis

Generation 1's best child reached authoritative `all_geomean
7.479704217303949` at `29,557,697` real tokens but was severely small-heavy;
generation 2's best reached only `6.37240578793014` at `56,709,809` tokens.
Those workflows allocated expensive turns using file changes, model decisions,
or fixed schedules rather than measured quality. Requiring a clean complete
full-workload improvement before allocating a release/submission turn should
reduce judge-directed and high-effort follow-up on regressions, while a max
cross-model reframe on every non-improving trial should keep architectural
diversity concentrated at demonstrated failures.

The early prediction is a correctness-passed authoritative
`all_geomean > 6.37240578793014` before `56,709,809` cumulative real agent
tokens. The primary prediction is a correctness-passed authoritative
`all_geomean > 17.369495194615535` before `467,345,199` cumulative real agent
tokens. Reaching either token boundary without its strictly higher score
falsifies that corresponding claim. Scores come only from the external
authoritative ledger and token counts from real session JSONL; the controller's
advisory CSV ratchet is not evaluation evidence.

## Exact structural diff from the frozen parent

- Remove `MODEL_0_explorer` (`MODEL_0/max`, generic actor) and `MODEL_1_optimizer`
  (`MODEL_1/max`, generic actor).
- Add `MODEL_1_trial` (`MODEL_1/high`, measured experiment actor),
  `MODEL_0_release_audit` (`MODEL_0/high`, evidence-triggered release actor), and
  `MODEL_0_profile_reframe` (`MODEL_0/max`, failed-trial profiling/reframe actor).
- Change the entry from `MODEL_0_explorer` to `MODEL_1_trial`.
- Remove unconditional edges `MODEL_0_explorer -> MODEL_1_optimizer` and
  `MODEL_1_optimizer -> MODEL_0_explorer`.
- Add two mutually exclusive edges from `MODEL_1_trial`: the strict new-valid-full
  ratchet condition goes to `MODEL_0_release_audit`; its deterministic complement
  goes to `MODEL_0_profile_reframe`.
- Add completion edges from each MODEL_0 actor back to `MODEL_1_trial`.
- Replace max/max alternation and fixed five-second sleeps with serialized
  high/high-or-max outcome routing, a shell-owned floating-point local-best
  ratchet, fixed evidence and transition files, two-second success pacing, and
  failure backoff capped at twenty seconds.

This is not a generation-1 solution-fingerprint/stall gate or route ballot: a
source edit and successful exit are insufficient to reach release. It is not a
generation-2 curriculum or cadence: there is no pass counter or scheduled role
frequency. It is not the replacement paired-hypothesis validity join: no plans
are paired and text schema validity never selects an edge.

## Execution and safety contract

`run.sh` implements all three nodes and four edges as a single-process state
machine. CSV fields used by the branch precede the quoted GPU field, so the
fixed comma parser reads the required columns deterministically. Missing or
malformed data fails closed to the reframe edge. Agent output is never executed
or parsed for control. The controller creates only fixed files under
`.runs/flow`, tracks its one foreground child or pause, cleans it up on signals,
and cannot grow retries or background workers.

All nodes operate only in the shared cell repository. Implementation edits are
confined to `solution/`; testing, profiling, committing, and submission use only
existing repository mechanisms. Prompts prohibit network downloads and edits
to `TASK.md`, workflow/workspace configuration, benchmarks, judge code or state,
ledgers, datasets, references, baselines, submission transport, or evaluation
harnesses. Workspace timeout, authoritative evaluation, and judge budget are
external.
