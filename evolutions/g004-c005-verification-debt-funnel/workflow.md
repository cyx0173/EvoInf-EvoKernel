# Verification-debt funnel

Candidate 5 replaces unconditional max/max alternation with a categorical local
verification funnel:

```text
                         COMPLETE ───────────────> MODEL_1_release_auditor (max)
                        /                                      |
MODEL_0_candidate_builder (high)                              |
                        \                                      v
                         INCOMPLETE -> MODEL_1_correctness_repair (high)
                        \                    |              |
                         ABSENT -> MODEL_1_measurement_recovery (low)
```

Every return path reaches `MODEL_0_candidate_builder`. Repair and measurement
visits are classified too: a newly complete certificate advances to release;
an incomplete recovery advances to repair; all other non-release outcomes
return to the builder after one bounded specialist visit.

The classifier is deliberately categorical and memoryless. It does not use the
numeric speedup as a routing threshold, compare against a prior best, preserve a
frontier, checkpoint or duel candidates, inspect authoritative judge state,
route on solution-content churn, ask a model for a ballot, or follow a fixed
counter/time curriculum. The only question is whether the immediately preceding
actor left complete, incomplete, or absent local verification debt.

## Falsifiable token-efficiency hypothesis

The parent spent max effort on both agents regardless of whether the current
solution was measurable or correct. This workflow predicts that a MODEL_0/high
builder followed by max-effort release work only after a complete local
certificate will prevent expensive auditing of broken or unmeasured candidates,
while one MODEL_1/high repair turn will salvage concrete failures and one MODEL_1/low
recovery turn will cheaply repair missing measurement discipline.

The early claim succeeds only if the workflow records a correctness-passed
authoritative `all_geomean > 5.326818427412817` before `56,923,445` cumulative
real agent tokens. The primary claim succeeds only if it records a
correctness-passed authoritative `all_geomean > 17.369495194615535` before
`467,345,199` cumulative real agent tokens. Reaching either token boundary
without its strict score improvement falsifies that claim. The mechanism claim
is independently falsified if none of the first four classified builder visits
reaches `COMPLETE`, because then the funnel failed to create release-ready work.
Authoritative comparisons and real token accounting remain external.

## Exact structural diff from the frozen parent

- Remove `MODEL_0_explorer` (`MODEL_0/max`, generic recurrent actor) and
  `MODEL_1_optimizer` (`MODEL_1/max`, generic recurrent actor).
- Add `MODEL_0_candidate_builder` (`MODEL_0/high`, bounded no-submit builder),
  `MODEL_1_correctness_repair` (`MODEL_1/high`, incomplete-certificate repair),
  `MODEL_1_measurement_recovery` (`MODEL_1/low`, absent-evidence recovery), and
  `MODEL_1_release_auditor` (`MODEL_1/max`, sole submission actor).
- Change the entry from `MODEL_0_explorer` to `MODEL_0_candidate_builder`.
- Remove the parent's unconditional `MODEL_0_explorer -> MODEL_1_optimizer` and
  `MODEL_1_optimizer -> MODEL_0_explorer` edges.
- Add three mutually exclusive COMPLETE/INCOMPLETE/ABSENT edges from the
  builder; two complementary edges from repair; three mutually exclusive edges
  from measurement recovery; and one completion edge from release back to the
  builder, exactly as enumerated in `graph.yaml`.
- Replace one MODEL_0/max call followed by one MODEL_1/max call on every cycle with a
  MODEL_0/high production turn and exactly one evidence-selected MODEL_1 turn:
  max for release, high for concrete failed-workload repair, or low for missing
  measurement recovery.
- Replace fixed sleeps with serialized single-child execution, fixed overwritten
  controller files, two-second success pacing, and capped 5/10/20-second failure
  backoff.

## Observable branch contract

`run.sh` resolves the shared repo from the launch directory, preferring the KDA
cell layout `${cell}/repo` and accepting the launch directory itself only when
it is the Git worktree with `solution/`. It refuses any other layout. The local
reader therefore uses `${resolved_repo}/benchmark.csv`, which is
`repo/benchmark.csv` in a normal KDA cell, never the defective cell-root
`benchmark.csv` path.

Before an evidence-producing node runs, the shell records the current benchmark
line count (zero when the file does not yet exist). Afterward it requires a
regular, non-symlink, readable file and validates the expected leading CSV
header. It examines only later rows for kernel `dsa_attention` and mode `fast`
or `full`:

- `COMPLETE`: at least one new row has a positive integer workload total, equal
  passed/total counts, and a finite positive numeric geomean.
- `INCOMPLETE`: at least one relevant new row exists, but none is complete.
- `ABSENT`: the exact complement, including a missing/unreadable/malformed file
  or no relevant new row.

The shell reads but never writes the benchmark. Repository benchmark commands
may append their normal records. Only the external authoritative judge can
establish the score used by evolution.

## Execution and safety

The runner starts each CLI with its current directory set to the resolved shared
repo, while controller state stays under the cell's `.runs/flow`. Prompts include
the cell's immutable `TASK.md` and require repository instructions to be read.
Agents may edit, test, commit, and submit only through that shared repo and only
as allowed by their node; the release auditor is the sole submitter.

No node may use the network, download or install anything, launch detached work,
or manually edit tasks, workspace configuration, benchmark scripts or records,
judge code or state, ledgers, datasets, references, baselines, submission
transport, or evaluation harnesses. One child or bounded pause is active at a
time, signals terminate it, and no per-cycle artifact or process accumulation is
possible. Workspace timeout and judge budget remain external.
