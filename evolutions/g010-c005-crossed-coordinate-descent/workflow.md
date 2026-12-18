# g010-c005: Crossed coordinate descent

This workflow divides optimization into two persistent code coordinates rather
than assigning the models different workloads, candidates, evidence channels, or
workflow phases. The partition coordinate covers dispatch, workload
classification, compile-time specialization boundaries, and interfaces between
variants. The body coordinate covers the inner kernel's tiling, memory movement,
instruction schedule, resource use, and numerical implementation.

The ring performs two crossed pairs. First, MODEL_0/high proposes a concrete
partition-coordinate delta without releasing it; MODEL_1/max verifies the inherited
state, responds on the body coordinate, reconciles the whole solution, and may
commit and submit. Then MODEL_1/high proposes a body-coordinate delta without
releasing it; MODEL_0/max verifies it, responds on the partition coordinate,
reconciles the whole solution, and may commit and submit. The next traversal
starts again from MODEL_0/high. Proposers edit and test real code, so no node is an
empty advisor or control loop. Responders are not required to preserve a bad
proposal and may repair or discard it after inspecting concrete evidence.

No captured model output is passed to another model. The only handoff is the live
repository itself. Calls are fresh and serialized, with exactly one model process
alive at a time. Each node runs once per visit regardless of exit status; status
only determines bounded pacing, never the next role.

## Falsifiable token-efficiency hypothesis

The parent spends max effort on two generic actors that can repeatedly rediscover
or overwrite both the dispatch policy and the inner kernel. Crossed coordinate
ownership should make the high-effort proposer turns narrower, reserve max effort
for concrete cross-coordinate integration, and prevent one model from becoming a
permanent release bottleneck. If this division is useful, each expensive responder
should inherit an actual edit on a complementary coordinate instead of paying to
reconstruct a prose plan.

The short-horizon prediction is a correctness-passed authoritative
`all_geomean > 4.597943399779631` before `34,562,602` cumulative real agent tokens,
strictly beating generation 9's best child at its token point. The intermediate
prediction is `all_geomean > 7.71163654974875` before `60,825,682` tokens. The
parent-level prediction is `all_geomean > 17.369495194615535` before
`467,345,199` tokens. Each claim is falsified when cumulative real MODEL_0 and
MODEL_1 session tokens reach its stated boundary without a correctness-passed
authoritative score strictly above the stated value. Local tests, commits, agent
claims, and advisory benchmark results cannot satisfy these predictions.

The coordination mechanism is additionally falsified if, across the first two
complete four-node traversals, proposer turns do not leave concrete tested deltas
predominantly on their named coordinate, or responders routinely replace those
deltas with unrelated clean-slate rewrites. This behavioral check is auditable
from Git and session records but never controls an edge.

## Exact structural diff from the frozen parent

- Change the entry from `MODEL_0_explorer` to `MODEL_0_partition_proposer`.
- Remove `MODEL_0_explorer:MODEL_0/max/generic actor` and
  `MODEL_1_optimizer:MODEL_1/max/generic actor`.
- Add `MODEL_0_partition_proposer:MODEL_0/high/partition-coordinate actor/no release`,
  `MODEL_1_body_responder:MODEL_1/max/body responder/release owner`,
  `MODEL_1_body_proposer:MODEL_1/high/body-coordinate actor/no release`, and
  `MODEL_0_partition_responder:MODEL_0/max/partition responder/release owner`.
- Remove `MODEL_0_explorer -> MODEL_1_optimizer` and
  `MODEL_1_optimizer -> MODEL_0_explorer`.
- Add the four-edge ring `MODEL_0_partition_proposer -> MODEL_1_body_responder ->
  MODEL_1_body_proposer -> MODEL_0_partition_responder -> MODEL_0_partition_proposer`.
- Replace two generic max turns per parent cycle with a crossed
  `MODEL_0/high -> MODEL_1/max -> MODEL_1/high -> MODEL_0/max` sweep. Over the same four
  invocations this replaces two max turns with two high turns while preserving one
  max integration turn from each model family.
- Alternate release ownership between the two max-effort responders; high-effort
  proposers may edit and test but may not commit or submit.
- Replace fixed five-second sleeps with two-second healthy pacing and capped
  `5/10/20`-second consecutive-failure backoff after every real node visit.

This is not generation 1 progress/stall gating or effort escalation: no source
fingerprint, failure class, or model output selects a role. It is not a generation
2 workload curriculum, roadmap, quota, or hypothesis join: both coordinates are
live on every solution, there is no workload phase, pass counter, plan artifact,
or fixed batch of refinements. It is not a generation 3 evidence router, tabu
memory, single owner, or candidate duel; generation 4 scheduling, handshake,
quorum, or verification funnel; generation 5 pipeline, shadow, semantic relay, or
resumed session; generation 6 escrow, race, sampler, or rollback; generation 7
cohabiting alternatives, token governor, interrupt, concurrency, submission
boundary, or source lease; or generation 8 complexity control, subtraction,
deadline, edit intent, or commit-coherence valve.

It also does not use generation 9's ancestry recombination, representation
rotation, release-before-edit covenant, diagnostic counterexample report, or
multi-commit hypothesis stack. Its distinguishing operator is crossed semantic
coordinate descent on one live implementation: each model proposes cheaply on
one coordinate and later releases expensively as responder on the other.

## Execution and safety

`run.sh` resolves the shared cell repository and launches every process from that
repository using only the exact allowed MODEL_0 and MODEL_1 commands. It keeps
only fixed, overwritten prompts, outputs, and transition receipts under
`.runs/flow`; no per-epoch collection grows. Signal handlers terminate and reap
the one tracked model or pause process. Prompts prohibit network access,
downloads, dependency installation, detached work, and edits to task/workflow
configuration, benchmarks, judge state, ledgers, datasets, references, baselines,
submission transport, or evaluation harnesses. Existing repository test and
submission commands remain available to the actors. Workspace timeout, judge
budget, authoritative scoring, token accounting, and early stop are external.
