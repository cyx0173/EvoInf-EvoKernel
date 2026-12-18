# Same-candidate reproducibility handshake

This candidate uses repeatability, rather than search history or a proxy for
progress, as its control signal:

```text
MODEL_1_candidate_builder (high; edit/test/full, no submit)
                    |
                    v
MODEL_0_repeat_probe (low; no source edits, repeat one full)
                    |
                    +-- matching complete rows, <= 1.08 ratio -->
                    |       MODEL_1_reproducible_release (max; sole submitter)
                    |                         |
                    +-- exact complement -----+--> next builder
```

The runner records the physical line count of the local benchmark CSV before
each of the first two agent visits and considers only rows appended by that
visit. A usable row must be `mode=full`, have a nonempty `kernel_sha` and
`harness_sha`, report `workloads_passed=workloads_total>0`, and have a finite
positive `geomean_speedup`. The latest usable builder row and latest usable
repeat row must identify the same kernel and harness. Their larger geomean
divided by their smaller geomean must be at most `1.08`.

The predicate is a total shell-owned partition. Agent failure, missing evidence,
an incomplete full run, identity mismatch, or excess dispersion takes the exact
complement back to the builder. Local measurements never claim authority and
are never compared with a historical local best.

## Falsifiable token-efficiency hypothesis

The frozen parent spends max effort on both sides of every handoff and reached
its best authoritative `all_geomean=17.369495194615535` at `467345199` real
agent tokens. Prior children often spent expensive turns reacting to file churn,
plans, history, or a single noisy measurement. A MODEL_1/high builder followed by
a MODEL_0/low repeat of the unchanged full candidate should reject unstable or
incomplete work before max-effort release and judge use, while retaining
MODEL_1/max only for candidates with reproducible aggregate evidence.

The primary hypothesis succeeds only if this workflow records a
correctness-passed authoritative `all_geomean > 17.369495194615535` before
`467345199` cumulative real MODEL_0 and MODEL_1 tokens. Reaching that token count
without the strict score improvement falsifies it. The early-efficiency
prediction is a correctness-passed authoritative
`all_geomean > 5.326818427412817` before `56923445` real tokens; missing that
boundary independently falsifies the claimed early advantage. Only external
ledger rows and real session-token snapshots can satisfy either claim.

## Exact structural diff from the frozen parent

- Remove `MODEL_0_explorer` (`MODEL_0/max`, generic actor) and `MODEL_1_optimizer`
  (`MODEL_1/max`, generic actor).
- Add `MODEL_1_candidate_builder` (`MODEL_1/high`, measured no-submit actor),
  `MODEL_0_repeat_probe` (`MODEL_0/low`, unchanged-candidate full-repeat advisor), and
  `MODEL_1_reproducible_release` (`MODEL_1/max`, audit and sole-submit actor).
- Change the entry from MODEL_0/max exploration to MODEL_1/high candidate building.
- Remove the parent's unconditional two-edge max/max alternation.
- Add builder-completion to repeat, two mutually exclusive certificate edges
  from repeat, and release-completion back to builder, for four edges total.
- Replace unconditional release opportunity with a per-visit two-run handshake:
  both processes must exit zero, both must append a complete full row for the
  same kernel and harness, and aggregate geomeans must agree within eight
  percent.
- Replace fixed five-second pauses with two-second success pacing and capped
  `5/10/20`-second failure backoff. Runtime prompts, outputs, certificates, and
  transition state overwrite fixed paths below `.runs/flow`.

This differs from generation 1's solution-change, failure/stall, and
model-ballot routes because neither source churn nor agent prose selects an
edge. It has no generation 2 fixed curriculum, pass quota, cadence, one-shot
campaign, or paired-plan validity join. It has no generation 3 historical
frontier/evidence ratchet, tabu memory, single-owner loop, authoritative
imbalance routing, or competing checkpointed challengers. It compares repeated
measurements of one unchanged candidate only.

## Repository-path and evidence contract

KDA starts the flow at the cell root and places the shared Git repository at
`repo/`. `run.sh` does not assume that `benchmark.csv` is at the cell root. It
resolves a Git top-level from `cell-root/repo` first, supports execution from the
repo itself as a guarded fallback, requires the resolved directory to contain
`solution/`, and derives `BENCHMARK_CSV` as
`$RESOLVED_REPO/benchmark.csv`. Every line-count or parse operation explicitly
checks that exact file exists; absence deterministically yields no certificate.
The reader never creates, truncates, or edits the CSV.

Agents run with the resolved repo as their working directory and act only
through that shared repo. Builder edits are confined to `solution/`; the repeat
probe and release node may not redesign or edit the candidate. Existing local
benchmark commands may append their normal evidence, and only the release owner
may commit and submit through existing repository mechanisms. Network downloads,
detached processes, and manual edits to task, workflow, workspace, benchmark or
judge machinery/records, ledgers, datasets, references, baselines, submission
transport, and evaluation harnesses are forbidden. Workspace timeout, judge
budget, parent comparison, and authoritative evaluation remain external.
