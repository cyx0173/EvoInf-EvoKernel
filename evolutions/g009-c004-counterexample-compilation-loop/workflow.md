# g009-c004: Counterexample-compilation loop

This workflow separates diagnostic search from incumbent mutation. A MODEL_0/high
advisor inspects the current repository and ordinary local evidence, but it may not
edit `solution/`, commit, or submit. It emits one concrete `COUNTEREXAMPLE_V1`
report naming the shape, regime, invariant, or resource bottleneck that should be
attacked next. A controller atomically seals at most 12,288 trailing bytes of the
report together with the process status. It does not execute the report, decide
whether it is good, or select a branch. MODEL_1/max then independently checks that
lead and owns one complete implementation, integration, testing, commit, and
optional submission turn.

The report is deliberately a narrow diagnostic boundary, not a proposal ballot,
edit intent, candidate patch, source lease, benchmark gate, or release
certificate. If MODEL_0 fails or emits nothing, the fixed successor still runs and
MODEL_1 diagnoses directly from the live repository. Only one model process runs at
a time, and both paths around the ring contain real bounded agent work.

## Falsifiable token-efficiency hypothesis

Prior generations repeatedly let both models rediscover and modify the same live
mechanism. Their best short-budget results nevertheless came from workflows that
kept a strong MODEL_1 convergence lane while giving MODEL_0 a cheaper, specialized
role. A counterexample-first division should spend MODEL_0 tokens locating a single
high-leverage failure of the incumbent and spend MODEL_1/max tokens only once on
closing or disproving it. Sole-writer custody should also avoid repair work caused
by speculative cross-model edits.

The short-horizon prediction is a correctness-passed authoritative
`all_geomean > 4.663971685760057` before `51,929,810` cumulative real agent tokens,
strictly improving generation 8's best child at its token point. The stronger
prediction is `all_geomean > 7.71163654974875` before `60,825,682` tokens, and the
primary parent-level prediction is `all_geomean > 17.369495194615535` before
`467,345,199` tokens. Reaching any stated token boundary without its corresponding
strict authoritative score improvement falsifies that claim. Local measurements,
report contents, commits, and agent assertions cannot satisfy a score claim.

The coordination mechanism is independently falsified if fewer than three of the
first four completed MODEL_0 turns identify one concrete workload or invariant and
one discriminating next experiment, or if MODEL_1 spends those turns implementing
unrelated broad rewrites without first checking the sealed lead. This mechanism
test is auditable from session output but never controls an edge.

## Exact structural diff from the frozen parent

- Change entry from `MODEL_0_explorer` to `MODEL_0_counterexample_miner`.
- Remove `MODEL_0_explorer:MODEL_0/max/generic actor` and replace it with
  `MODEL_0_counterexample_miner:MODEL_0/high/read-only advisor`.
- Remove `MODEL_1_optimizer:MODEL_1/max/generic actor` and replace it with
  `MODEL_1_counterexample_closer:MODEL_1/max/sole implementation and release actor`.
- Add `challenge_seal:controller`, which copies no source and deterministically
  publishes a fixed-size, non-executable diagnostic report plus integer status.
- Remove parent edges `MODEL_0_explorer -> MODEL_1_optimizer` and
  `MODEL_1_optimizer -> MODEL_0_explorer`.
- Add `MODEL_0_counterexample_miner -> challenge_seal`,
  `challenge_seal -> MODEL_1_counterexample_closer`, and
  `MODEL_1_counterexample_closer -> MODEL_0_counterexample_miner`.
- Reduce MODEL_0 effort from max to high, prohibit it from incumbent mutation and
  release, retain MODEL_1 at max, and make MODEL_1 the sole writer/committer/submitter.
- Replace direct generic alternation and fixed five-second sleeps with a sealed
  12,288-byte counterexample channel, two-second healthy pacing, and capped
  `5/10/20`-second process-failure backoff.

This is not a generations 1-2 progress gate, rescue escalation, curriculum,
quota, roadmap, or hypothesis vote: report contents never select a node and there
is no phase counter. It is not a generation-3 frontier ratchet, tabu sampler,
benchmark router, single-owner continuation, or candidate duel. It is not a
service queue, reproducibility handshake, duration gate, reviewer quorum,
verification funnel, snapshot/shadow pipeline, persistent session, bidirectional
semantic relay, escrow, rollback, race, content sampler, live weave, consultation
interrupt, submission baton, or source lease. It also uses none of generation
8's source-surface, subtractive/rebuild, deadline, write-ahead-intent, or
commit-coherence controls. Its distinguishing operator is a one-way compilation
from a read-only concrete counterexample into a sole writer's next experiment.

## Execution and safety

`run.sh` resolves the shared cell repository, starts every model from that same
repository, and stores only overwritten controller artifacts under `.runs/flow`.
The exact allowed MODEL_0 and MODEL_1 CLI mappings are used. Signal handlers
terminate and reap the one tracked model or pause process. Prompts prohibit
network access, downloads, dependency installation, detached work, and manual
edits to task or agent instructions, workflow/workspace controls, benchmarks,
judge state, ledgers, datasets, references, baselines, submission transport, or
evaluation harnesses. Agents use only existing repository tools. Workspace
timeout, judge budget, authoritative scoring, token accounting, and early stop
remain external.
