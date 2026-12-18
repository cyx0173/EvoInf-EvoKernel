# Fixed cross-workload curriculum

Generation 1's strongest early workflow reached authoritative `all_geomean
7.479704217303949` at `29,557,697` real tokens, but its best artifact was sharply
imbalanced: `small_geomean=11.181181555629319` and
`large_geomean=1.497860344384709`. All five prior proposal families routed on a
solution-content change, a stall/failure, or a model-produced triage decision.
This candidate deliberately uses none of those proxies.

It runs a fixed, serialized curriculum:

```text
MODEL_0_large_architect (high; edits/tests, no submission)
             |
             v
MODEL_0_small_tuner (low; one conservative edit/test, no submission)
             |
             v
MODEL_1_integrator (max; full coverage, repair/revert, sole submitter)
             |
             +-----------------------------------------------> repeat
```

The two MODEL_0 passes are batched before one max-effort MODEL_1 pass. This makes the
large/small objective split explicit and prevents the judge budget from being
spent on partially integrated specialist states. The shell does not infer
progress from file churn and does not trust an agent ballot to select a route.
Every completed process, including a failed one, advances to the next phase
after a bounded status-aware pause.

## Falsifiable token-efficiency hypothesis

A dedicated large-workload architecture pass followed by a cheap conservative
small-workload pass will give one max-effort integrator a more balanced candidate
than generic or fingerprint-gated turns, while batching both specialties behind
one submission owner will reduce duplicated max-effort context and premature
submissions.

The primary hypothesis succeeds only if this workflow records a
correctness-passed authoritative `all_geomean > 17.369495194615535` before or at
`467345199` cumulative real agent tokens, the frozen parent's best point. It is
falsified if that token point is reached without a strictly higher score. The
early-efficiency prediction is independently falsifiable: it should exceed
`7.479704217303949` before or at `29,557,697` tokens; missing that threshold
refutes the claimed early benefit even if a later result eventually beats the
parent.

## Exact structural diff from the frozen parent

- Remove `MODEL_0_explorer` (`MODEL_0/max`, generic actor) and `MODEL_1_optimizer`
  (`MODEL_1/max`, generic actor).
- Add `MODEL_0_large_architect` (`MODEL_0/high`, large-regime actor, no submission),
  `MODEL_0_small_tuner` (`MODEL_0/low`, narrow small-regime actor, no submission), and
  `MODEL_1_integrator` (`MODEL_1/max`, cross-workload integrator and sole submitter).
- Change the entry from the generic MODEL_0/max explorer to the MODEL_0/high
  large-workload specialist.
- Remove the two unconditional parent edges `MODEL_0_explorer -> MODEL_1_optimizer`
  and `MODEL_1_optimizer -> MODEL_0_explorer`.
- Add the fixed three-edge ring `MODEL_0_large_architect -> MODEL_0_small_tuner ->
  MODEL_1_integrator -> MODEL_0_large_architect`. Each edge is selected solely by
  observable process completion, regardless of exit status.
- Replace max/max alternation with a high/low/max workload curriculum. Unlike all
  generation-1 proposals, there is no solution fingerprint, stall rescue,
  change gate, route ballot, advisor artifact, conditional effort escalation, or
  retry self-edge.
- Replace fixed five-second post-call sleeps with two seconds after success and
  bounded 5/10/20-second pauses after consecutive failures. Each graph visit
  invokes its node once; a failure advances rather than spawning or retrying an
  uncontrolled process.

## Execution and safety contract

`run.sh` rewrites one fixed prompt file under `.runs/flow`, starts at most one
agent process, waits for it, records no per-cycle prompt copies, and terminates
the tracked child on `HUP`, `INT`, `TERM`, or shell exit. Both specialists and
the integrator work only through the shared cell repository. Implementation
edits are confined to `solution/`; only existing local test and submission
commands may be used; network downloads and edits to task, workspace,
benchmark, judge, dataset, ledger, reference, baseline, or harness files are
forbidden. The external controller remains the sole owner of workspace timeout,
authoritative evaluation, and judge budget.
