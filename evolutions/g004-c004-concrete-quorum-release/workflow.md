# Concrete-candidate two-key release

This candidate puts a cheap, adversarial review transaction between implementation
and scarce max-effort release work:

```text
MODEL_0_candidate_producer (high; edit/test, no submit)
                    |
                    v
       freeze exact solution/ snapshot
                    |
                    v
MODEL_1_safety_review (low, read-only) -> MODEL_0_value_review (low, read-only)
                    |                         |
                    | both valid ACCEPT       | exact complement
                    v                         v
       MODEL_1_release (max, sole submitter) MODEL_1_remediation (high, no submit)
                    |                         |
                    +-----------> fresh producer <----------+
```

The two reviewers see the same concrete implementation, not competing plans or
checkpoints. MODEL_1 reviews correctness and release risk; MODEL_0 independently
reviews performance plausibility and cross-regime value. Each output must be
exactly two lines:

```text
decision=ACCEPT|REJECT
reason=<nonempty single line>
```

Both processes must exit zero, both ballots must be valid `ACCEPT` ballots, and
neither read-only reviewer may change `solution/`. The shell snapshots the
candidate before review, fingerprints it after each reviewer, and restores the
snapshot if a reviewer violates the read-only contract. Invalid output, process
failure, mutation, or either `REJECT` takes the exact complementary remediation
edge. The first ballot is held only in a non-exported shell variable and is
absent from the filesystem while the second reviewer runs. Review text is never
executed. Only `MODEL_1_release` may submit.

## Falsifiable token-efficiency hypothesis

The frozen parent spent max effort on every MODEL_0 and MODEL_1 turn and reached its
best authoritative `all_geomean=17.369495194615535` at `467345199` real agent
tokens. Prior children often spent expensive turns on unmeasured directions or
used file churn, schedules, local score ratchets, or authoritative feedback to
allocate roles. This mutation instead spends MODEL_0/high on one implemented
candidate and two low-effort independent reviews to decide whether that exact
candidate deserves MODEL_1/max release; rejected candidates receive MODEL_1/high
repair without consuming judge budget.

The primary claim succeeds only if a correctness-passed authoritative
`all_geomean > 17.369495194615535` is recorded before `467345199` cumulative
real MODEL_0/MODEL_1 tokens. Reaching that token count without the strict score
improvement falsifies it. The early-efficiency claim is independently
falsifiable: the flow must exceed generation 3's best child score
`5.326818427412817` before `56923445` tokens. The protocol-level prediction is
that at least three of the first four completed review transactions produce two
parseable ballots; fewer than three falsifies the claim that low-effort quorum
review is reliable enough to save expensive release work.

## Exact structural diff from the frozen parent

- Remove `MODEL_0_explorer` (`MODEL_0/max`, generic actor) and `MODEL_1_optimizer`
  (`MODEL_1/max`, generic actor).
- Add `MODEL_0_candidate_producer` (`MODEL_0/high`, concrete no-submit actor),
  `MODEL_1_safety_review` (`MODEL_1/low`, read-only correctness key),
  `MODEL_0_value_review` (`MODEL_0/low`, read-only value key), `MODEL_1_release`
  (`MODEL_1/max`, sole submitter), and `MODEL_1_remediation` (`MODEL_1/high`,
  no-submit repair actor).
- Change the entry from the generic MODEL_0/max explorer to the MODEL_0/high concrete
  producer.
- Remove the parent's two unconditional alternating edges.
- Add producer-to-safety-review and safety-review-to-value-review completion
  edges; two complementary quorum edges from value review to release or
  remediation; and completion edges from both actors back to the producer.
- Replace unconditional max/max alternation with high/low/low followed by one
  outcome-selected max or high turn. Submission has one owner and is possible
  only on the dual-accept branch.
- Add one fixed solution snapshot, exact two-line ballot validation, reviewer
  mutation detection and restoration, fixed overwritten runtime records,
  single-child signal cleanup, two-second success pacing, and capped
  `5/10/20`-second failure backoff.

Unlike generation 1's change, stall, and single route-ballot gates, the quorum
does not decide which optimization direction to explore and does not treat a
content delta as progress; it authorizes release of one already implemented
candidate. Unlike generation 2's dual-hypothesis validity join, syntax alone
does not earn an actor turn and no proposal pair is fused. Unlike generation
3's checkpointed duel, there is one candidate and no score comparison. The
workflow deliberately has no local benchmark reader, so it cannot repeat the
cell-root versus `repo/benchmark.csv` defect.

## Execution and safety contract

`run.sh` resolves the actual shared repository as `repo/` when run from a KDA
cell root and falls back to the current directory only when already inside the
repo. It validates that `solution/` is a real directory before snapshotting.
Every agent process starts with that resolved repository as its working
directory. Runtime prompts, ballots, snapshot, and the latest transition are
fixed files under `.runs/flow`; no per-cycle process or artifact growth occurs.

Agents may edit, test, commit, and submit only through the shared cell repo and
only as their role permits. Prompts prohibit network access, detached work, and
edits to task, workflow/workspace configuration, benchmark scripts or generated
records, judge state, ledgers, datasets, references, baselines, submission
transport, and evaluation harnesses. Local evidence is advisory; authoritative
scoring, token accounting, workspace timeout, and judge budget remain external.
