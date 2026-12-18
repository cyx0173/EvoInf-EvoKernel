# Gated convergence workflow

This candidate replaces unconditional max-effort alternation with a cheap,
read-only routing decision. Each cycle starts with MODEL_0 at low effort. It inspects
the current solution and emits one fixed-format ballot. A uniquely parseable
`decision=EXPLORE` sends the repo through MODEL_0/high before MODEL_1/max; every other
observable outcome goes directly to MODEL_1/max. MODEL_1 remains the implementation
owner and returns the graph to triage after each turn.

## Falsifiable token-efficiency hypothesis

The frozen parent spends a MODEL_0/max turn before every MODEL_1/max turn even when the
repo already contains a strong direction that mainly needs verification or
workload-specific convergence. A low-effort read-only gate should route at least
half of post-bootstrap cycles directly to MODEL_1 and thereby remove at least half
of the parent's expensive MODEL_0 actor turns, while retaining MODEL_0/high exploration
when the current strategy is genuinely exhausted.

The mutation succeeds on the primary test if it obtains an authoritative
`all_geomean` strictly above the parent's best `17.369495194615535` at no more
than the parent's `467345199` real-agent-token point. Its stronger efficiency
prediction is at least 20% fewer real agent tokens to the first score above that
threshold. The routing mechanism's supporting prediction is that, after the first
three completed triages, at least 50% of valid routes are REFINE. Failure to beat
the parent by its token point falsifies the primary hypothesis; an EXPLORE rate
above 50% also falsifies the claimed mechanism even if the score improves.

## Exact structural diff from the frozen parent

- Nodes increase from two to three.
- Replace `MODEL_0_explorer` at max effort with `MODEL_0_triage`, a low-effort,
  read-only advisor that emits a machine-parseable route ballot.
- Add a conditional `MODEL_0_explorer` actor at high effort; MODEL_0/max is removed.
- Replace the generic `MODEL_1_optimizer` with `MODEL_1_converger` at the same max
  effort, and make it the mandatory implementation, validation, and submission
  owner after either route.
- Replace the two unconditional alternation edges with four executable edges:
  triage-to-explorer on one unambiguous EXPLORE ballot, triage-to-converger on the
  complementary fail-closed condition, explorer-to-converger on process exit,
  and converger-to-triage on process exit.
- Replace fixed five-second sleeps with two seconds after success and exponential
  failure backoff of 5, 10, 20, 40, then at most 60 seconds.
- Keep execution sequential and use fixed `latest` prompt/output files, so the
  cycle cannot accumulate background agents or unbounded per-cycle artifacts.

## Deterministic branch contract

The shell counts standalone ballot lines in the completed triage output. Exactly
one `decision=EXPLORE` and zero `decision=REFINE` lines selects exploration.
Everything else—including command failure, no marker, both markers, or duplicate
markers—selects refinement. The actors execute serially in the same cell repo;
the flow itself never changes workspace timeout or judge budget.
