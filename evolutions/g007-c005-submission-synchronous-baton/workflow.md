# Submission-synchronous first-event baton

This workflow changes the unit of collaboration from “one unconstrained model
session” to “one submission opportunity or one voluntary exit, whichever is
observed first”:

```text
arm MODEL_1 watch -> MODEL_1/max convergence sprint -> settle first event
       ^                                             |
       |                                             v
settle first event <- MODEL_0/high discontinuity sprint <- arm MODEL_0 watch
```

Before each actor starts, the controller records the sorted set of existing
cell-scoped `feedback.txt` paths. While the actor runs, it checks once per
second for either a new path or process exit. A newly visible feedback path has
declared priority when both are first observed in the same poll; the controller
then terminates and reaps the actor. If no new path appears, ordinary process
exit ends the sprint. Either outcome follows the same edge to the other model.
The controller does not open or classify feedback, and missing judge visibility
degrades safely to process-exit handoffs.

MODEL_1/max is the convergence actor. MODEL_0/high is a full live-repository actor
asked to create an architectural or workload-specialization discontinuity.
Both may edit and test in the shared repo and make at most one justified
submission per visit. They receive no model-output relay, plan, vote, copied
candidate, resumed session, or shell quality judgment.

## Falsifiable token-efficiency hypothesis

Prior evidence shows that full implementation actors can climb quickly, but
unbounded fresh turns can continue consuming reasoning after a scarce judge
event has already produced the most useful new information for the other model.
A submission-synchronous baton should keep the productive MODEL_1/max and
MODEL_0/high pairing while truncating post-feedback overrun and exposing each new
submitted state promptly to a fresh complementary actor.

The early claim is a correctness-passed authoritative
`all_geomean > 4.9017729666578775` before `35,184,373` cumulative real agent
tokens. The stronger child-frontier claim is
`all_geomean > 7.71163654974875` before `60,825,682` tokens. The primary claim
is `all_geomean > 17.369495194615535` before `467,345,199` tokens. Reaching any
stated token boundary without its strict score improvement falsifies that
claim. The mechanism is independently falsified if none of the first four
observed new feedback paths preempts a still-running actor. Only external
authoritative ledger rows and real MODEL_0/MODEL_1 session accounting satisfy the
score and token claims.

## Exact structural diff from the frozen parent

- Replace entry actor `MODEL_0_explorer` with shell controller
  `arm_MODEL_1_watch`.
- Remove generic recurrent `MODEL_0_explorer` (`MODEL_0/max`) and
  `MODEL_1_optimizer` (`MODEL_1/max`).
- Add `MODEL_1_submission_sprint` (`MODEL_1/max`), a one-submission convergence
  actor, and `MODEL_0_submission_sprint` (`MODEL_0/high`), a one-submission
  discontinuity actor.
- Add four shell-only nodes: `arm_MODEL_1_watch`, `settle_MODEL_1_boundary`,
  `arm_MODEL_0_watch`, and `settle_MODEL_0_boundary`. They launch no model and only
  maintain fixed controller files below `.runs/flow`.
- Remove the parent's two process-exit-only edges. Add the six-edge ring in
  `graph.yaml`; each actor edge completes at the first new-feedback-or-exit
  observation, and each settlement unconditionally hands off to the other
  model.
- Reduce MODEL_0 effort from `max` to `high`; retain MODEL_1 at `max`. Both actors
  remain real editors, testers, and potential submitters rather than advisors.
- Replace fixed five-second sleeps with one-second bounded polling, two-second
  normal pacing, and capped `5/10/20`-second failure backoff. At most one agent
  runs at a time, and signal cleanup terminates and reaps it.

This does not repeat earlier quality gates or routers: feedback content, exit
status, source changes, scores, ballots, validity, and workload balance never
choose the next role. It is not a fixed multi-stage workload curriculum, score
ratchet, continuation policy, candidate duel, fair queue, handshake, quorum,
verification funnel, snapshot or completion pipeline, relay or context braid,
quarantine or escrow, role sampler, preflight race, or failure-atomic rollback.
Its only new control variable is a repository-native submission event used as a
preemptive node boundary, with one unconditional successor.

## Execution and safety contract

The runner resolves the shared Git repo at `./repo` in a normal KDA cell, with
a guarded direct-repository fallback, and runs both agents from that repo.
Controller state stays under the launch cell's `.runs/flow`; `.runs/MODEL_1` is
used as `MODEL_1_HOME`, and `.runs/MODEL_0/provider.env` is loaded when present.
The controller only lists feedback paths and never reads, creates, truncates,
or edits feedback, benchmark, ledger, judge, or harness files.

Agent prompts permit inspection, solution editing, local tests, commits, and a
single submission only through existing shared-repository mechanisms. They
forbid network downloads or installs, detached processes, and edits to task or
agent instructions, workflow/workspace configuration, benchmark or judge
machinery and records, ledgers, datasets, references, baselines, submission
transport, or evaluation harnesses. Workspace timeout, submission budget,
authoritative scoring, parent comparison, and token accounting stay external.
