# Dual-hypothesis join

This replacement tests whether proposal diversity is more valuable than another
fixed optimization curriculum. A normal cycle is:

```text
MODEL_1_hypothesis (low, read-only, implementation lens)
                 |
                 v
MODEL_0_hypothesis (low, read-only, architecture lens)
                 |
                 +-- both exits zero and both schemas valid --> MODEL_1_fusion (max)
                 |
                 +-- deterministic complement -------------> MODEL_0_recovery (high)
                                                                  |
                 <---------------- fresh pair --------------------+
```

The two advisors inspect the same shared state because neither is allowed to
edit, test, or submit, and the MODEL_0 prompt does not contain the MODEL_1 output.
Each must return exactly one nonempty line for `proposal_id`, `bottleneck`,
`change`, `check`, and `risk`. The shell checks only exit status, field counts,
nonempty values, and the expected ID. It does not score the prose or execute it.
When both lanes are valid, MODEL_1/max receives both as untrusted hypotheses and
owns selection, implementation, testing, rollback, and justified submission.
Otherwise MODEL_0/high receives no malformed text and performs one independent
recovery actor turn.

## Falsifiable token-efficiency hypothesis

The frozen max/max parent repeatedly spends an expensive turn discovering a
direction and another expensive turn interpreting it. Two independent low-cost
lenses should expose both implementation detail and architectural alternatives
before the single expensive actor starts, reducing max-effort rediscovery and
raising the value of each implementation turn. Unlike a recurring roadmap, the
pair is regenerated from the exact current repo before every actor turn.

The early prediction succeeds only if this workflow records a
correctness-passed authoritative `all_geomean > 6.37240578793014` by at most
`56,709,809` cumulative real agent tokens, strictly improving generation 2's
best observed non-dominated point. The parent-level prediction succeeds only if
it records `all_geomean > 17.369495194615535` before `467,345,199` cumulative
real tokens. Missing either token/score threshold falsifies its corresponding
claim. The mechanism prediction is that at least three of the first four
completed joins take the valid-pair fusion edge; fewer than three falsifies the
claim that cheap structured hypotheses reliably feed the expensive actor.

## Exact structural diff from the frozen parent

- Remove `MODEL_0_explorer` (`MODEL_0/max`, generic actor) and `MODEL_1_optimizer`
  (`MODEL_1/max`, generic actor).
- Add `MODEL_1_hypothesis` (`MODEL_1/low`, read-only implementation advisor),
  `MODEL_0_hypothesis` (`MODEL_0/low`, independent architecture advisor),
  `MODEL_1_fusion` (`MODEL_1/max`, paired-hypothesis actor), and `MODEL_0_recovery`
  (`MODEL_0/high`, invalid-evidence fallback actor).
- Change the entry from recurring MODEL_0/max exploration to the MODEL_1/low
  hypothesis lane.
- Remove the parent's two unconditional alternating edges.
- Add the advisor handoff, two complementary schema/exit-status edges at the
  join, and one completion edge from each actor back to a fresh pair, exactly as
  enumerated in `graph.yaml`.
- Replace one max-effort MODEL_0 call per max-effort MODEL_1 call with two independent
  low-effort advisory calls per normal max-effort MODEL_1 actor call. MODEL_0/high is
  paid only when proposal evidence is missing or malformed.
- Replace fixed five-second alternation with a four-state diamond, fixed
  atomically replaced handoff files, two-second success pacing, and capped
  5/10/20-second failure backoff.

This is not a generation-1 content-change/stall/ballot gate, nor a generation-2
workload curriculum, fixed horizon, roadmap quota, one-shot campaign, or
cadenced map/build/reset schedule. Control depends only on whether two
independent typed artifacts exist and are syntactically usable for the immediate
join.

## Execution and code-generation strategy

`run.sh` compiles the graph into an explicit four-state dispatcher. Advisor
stdout is atomically overwritten at fixed paths, the validator is a closed
shell predicate, and the two join outcomes are a total complement. No model
text is evaluated by the shell. Every visit runs one foreground agent process;
signals terminate that process or the current bounded pause. There are no retry
self-loops, background workers, per-cycle files, or internally changed budgets.

Agents operate only in the shared cell repository. Actors may edit `solution/`,
test, commit, and submit only through existing repository mechanisms. Prompts
forbid network downloads and edits to TASK.md, workspace configuration,
benchmarks, judge code or state, ledgers, datasets, references, baselines,
submission transport, and evaluation harnesses. Authoritative scoring,
workspace timeout, and judge budget remain external.
