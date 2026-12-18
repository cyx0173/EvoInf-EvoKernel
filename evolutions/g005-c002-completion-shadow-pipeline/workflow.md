# Completion-triggered shadow pipeline

Candidate 2 replaces sequential max/max alternation with a nonblocking pipeline:

```text
launch MODEL_0/low read-only shadow ───────────────┐
              |                                | may remain alive
              v                                |
run MODEL_1/max incumbent owner <────────────────┘
              |
              +-- shadow finished: harvest output, launch a fresh shadow
              |
              +-- shadow running:  run another complete MODEL_1 owner turn
```

Only MODEL_1 may edit, test, commit, or submit. MODEL_0 is a speculative read-only
counterfactual advisor. Its output cannot route a candidate, approve a release,
or block MODEL_1. A completed, exit-zero, nonempty response is atomically capped
and published for a later owner turn; failed or empty output leaves the previous
advice unchanged. If the shadow has not finished when MODEL_1 exits, it remains the
single in-flight shadow while MODEL_1 immediately takes another full turn.

The two outgoing owner edges are a closed shell-observable partition: the
tracked MODEL_0 PID is either still running or it is not. The owner self-edge is not
an empty retry; it launches a fresh MODEL_1/max invocation. At most two agent
processes exist, and signal cleanup terminates both. Process failures receive
bounded pacing, while the external workspace owns timeout and judge limits.

## Falsifiable token-efficiency hypothesis

Hiding low-effort cross-model counterfactual search behind the sole max-effort
implementation owner will remove coordination wait, avoid repeated repository
reacquisition by a second actor, and spend far fewer MODEL_0 tokens than the
parent's mandatory MODEL_0/max half-cycles. The one-writer rule should also prevent
weak advisory edits from displacing a strong incumbent.

The hypothesis predicts both of the following authoritative outcomes:

- `all_geomean > 7.479704217303949` by at most `29,557,697` cumulative real
  MODEL_0/MODEL_1 tokens, matching the strongest prior child's early token point.
- `all_geomean > 17.369495194615535` before `467,345,199` cumulative real agent
  tokens, strictly beating the frozen parent's best score before its tokens at
  best.

Failure to meet either corresponding score/token boundary falsifies that part
of the claim. Local `benchmark.csv` rows, advisor prose, unsubmitted candidates,
and non-authoritative results do not count.

## Exact structural diff from the frozen parent

- Remove `MODEL_0_explorer` (`MODEL_0`, max, generic actor) and `MODEL_1_optimizer`
  (`MODEL_1`, max, generic actor).
- Add `MODEL_0_shadow_prefetch` (`MODEL_0`, low, read-only asynchronous advisor) and
  `MODEL_1_incumbent_owner` (`MODEL_1`, max, sole live-repo actor and submitter).
- Change the entry from `MODEL_0_explorer` to `MODEL_0_shadow_prefetch`.
- Remove unconditional sequential edges `MODEL_0_explorer -> MODEL_1_optimizer` and
  `MODEL_1_optimizer -> MODEL_0_explorer`.
- Add `MODEL_0_shadow_prefetch -> MODEL_1_incumbent_owner` immediately after one
  shadow PID is recorded.
- Add complementary completion-boundary edges from `MODEL_1_incumbent_owner`: a
  finished shadow is reaped and refreshed through `MODEL_0_shadow_prefetch`; a
  still-running shadow remains in flight while a fresh full owner invocation
  takes the `MODEL_1_incumbent_owner` self-edge.
- Replace fixed five-second sleeps with two-second success pacing and capped
  5/10/20-second failure backoff.
- Replace sequential single-agent execution with bounded two-process overlap,
  a one-writer live repository, one atomically overwritten advice mailbox, and
  cleanup of both tracked children on `HUP`, `INT`, `TERM`, or shell exit.

This differs from earlier generations' solution-change/stall gates and model
routes; fixed sequential curricula, quotas, and validity joins; score ratchets,
tabu routers, continuations, feedback routes, and checkpoint duels; and
service-time fairness, reproducibility gates, duration allocation, concrete
quorums, and verification-debt funnels. Scheduling depends only on whether one
already-running speculative child has completed, not on model text, solution
content, elapsed thresholds, benchmark scores, or authoritative feedback.

Both agents run from the shared cell repo. They may use only existing
repository-provided mechanisms and must not use network downloads or modify
TASK.md, workflow/workspace configuration, benchmark or judge code/data,
ledgers, datasets, references, baselines, submission transport, or harnesses.
