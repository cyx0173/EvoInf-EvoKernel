# Authoritative frontier ratchet

This candidate makes the external judge event—not source churn, an agent ballot,
or a fixed turn counter—the workflow's control signal:

```text
                                  accepted strict all-geomean improvement
                           +------------------------------------------------+
                           |                                                |
                           v                                                |
                  MODEL_1_frontier_driver(max, sole submitter) -------------+
                           |
                           +-- accepted plateau, large <= small --> MODEL_0_large_breaker(max) --+
                           +-- accepted plateau, small < large  --> MODEL_0_small_guard(high) --+
                           +-- no new feedback -----------------> MODEL_0_search_reframe(high) --+--> driver
                           +-- rejection/error/unusable --------> MODEL_1_validity_repair(high) -+
```

The controller snapshots paths matching `.runs/judge/results/**/feedback.txt`.
These are cell-scoped, judge-written feedback files. It never edits that tree.
For each driver turn it considers only paths not previously seen. If several
accepted results arrive, it selects the greatest parsed `all` geomean, breaking
an exact tie by the lexicographically first feedback path. The five driver
outcomes in `graph.yaml` are mutually exclusive and exhaustive.

## Falsifiable token-efficiency hypothesis

The parent eventually found `all_geomean 17.369495194615535`, but required
`467345199` real agent tokens while paying for a MODEL_0/max handoff after every
MODEL_1/max exit. Prior children saved tokens but spent turns on content-change
classification, fixed role schedules, or proposal plumbing and never preserved
the parent's long productive exploitation runs.

This mutation predicts that keeping MODEL_1/max in place after every measured
frontier improvement, and buying cross-model work only after a measured plateau
or missing judge event, will record a correctness-passed authoritative
`all_geomean > 17.369495194615535` before `467345199` cumulative real MODEL_0 and
MODEL_1 tokens. Reaching that token count without the strict score improvement
falsifies the primary hypothesis. Its early-efficiency prediction is a strict
`all_geomean > 6.37240578793014` by at most `56709809` real tokens; missing that
score at that token point independently falsifies the claimed early advantage.

A mechanism-level prediction is also auditable: after any accepted plateau that
routes through either MODEL_0 regime breaker, one of the next two accepted
submissions should establish a new per-flow all-geomean best. If no such
improvement occurs, that plateau intervention failed even if a later unrelated
turn succeeds. Only authoritative feedback and external session-token snapshots
can satisfy these claims.

## Exact structural diff from the frozen parent

- Remove `MODEL_0_explorer` (`MODEL_0/max`, generic recurrent actor) and
  `MODEL_1_optimizer` (`MODEL_1/max`, generic recurrent actor).
- Add `MODEL_1_frontier_driver` (`MODEL_1/max`, bounded actor and sole submitter),
  `MODEL_0_large_breaker` (`MODEL_0/max`, measured large-regime actor),
  `MODEL_0_small_guard` (`MODEL_0/high`, measured small-regime actor),
  `MODEL_0_search_reframe` (`MODEL_0/high`, no-feedback actor), and
  `MODEL_1_validity_repair` (`MODEL_1/high`, rejected-feedback actor).
- Change the entry from MODEL_0 exploration to the MODEL_1 frontier driver.
- Remove the parent's two unconditional alternating edges.
- Add five complementary judge-event edges out of the driver and four helper
  completion edges back to it, exactly as enumerated in `graph.yaml`.
- Replace mandatory max/max alternation with a reward-preserving driver
  self-edge after a strict authoritative improvement and conditional one-turn
  spokes for plateau, absent feedback, or invalid feedback.
- Replace fixed five-second sleeps with two-second success pacing and capped
  5/10/20-second failure backoff. Runtime prompts, feedback bundles, best-score
  state, and the latest transition overwrite fixed files under `.runs/flow`;
  the seen-path manifest grows only with the externally bounded judge budget.

This is not a generation-1 solution-fingerprint/stall gate or model-selected
route. It is also not a generation-2 fixed workload curriculum, horizon, quota,
one-shot campaign, modulo cadence, or the replacement proposal-validity join.
Role allocation is determined after each sole-submitter turn by a newly arrived
authoritative outcome and its measured weakest regime.

## Execution and safety contract

`run.sh` is a five-state serialized dispatcher. The driver self-edge always
runs another complete agent session, and every helper edge runs a complete
session before returning. At most one tracked agent or bounded-pause process is
alive. INT, TERM, and HUP terminate it; process failure affects pacing but does
not create a retry subgraph.

Actors work only in the shared cell repository. The driver may submit at most
one justified artifact per visit using the existing repository path, then must
yield after feedback. Helpers may implement and locally test but cannot submit.
Prompts prohibit network downloads, background work, controller-state edits,
and edits to TASK.md, workspace configuration, benchmark/judge/harness code or
data, ledgers, references, baselines, datasets, or submission transport. Local
tests may create only their normal repository-generated evidence. Workspace
timeout, judge budget, correctness, scoring, and token accounting stay external.
