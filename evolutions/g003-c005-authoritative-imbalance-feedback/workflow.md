# Authoritative-imbalance feedback controller

This candidate replaces proxy-driven routing and scheduled role curricula with
closed-loop allocation from newly observed authoritative workload evidence:

```text
                                  no new correct authoritative artifact
                              +------------------------------------------> MODEL_0_novelty(high)
                              |                                                 |
MODEL_1_release(max, submitter) +-- new row; large < 0.60 * small --------> MODEL_0_large_architect(max)
        ^                     |                                                 |
        |                     +-- new row; large >= 0.60 * small --------> MODEL_1_balancer(high)
        |                                                                       |
        +------------------------- every specialist invocation exits -----------+
```

`MODEL_1_release` is the only node permitted to submit. After it exits, the shell
looks upward from the shared cell repository for the nearest readable
`.judge/ledger.csv`. It never writes that file. It selects the latest row whose
`source` is `authoritative`, whose correctness flag is true, and whose small and
large geomeans are finite and positive. An artifact digest (falling back to the
submission ID) is compared with the last digest atomically stored under
`.runs/flow`.

The three release edges are a total deterministic partition:

- no newly observed usable artifact, including absent or temporarily incomplete
  evidence, routes to `MODEL_0_novelty`;
- a new artifact with `large_geomean < 0.60 * small_geomean` routes to
  `MODEL_0_large_architect`;
- every other new usable artifact routes to `MODEL_1_balancer`.

The runner does not compare the child with the parent and does not stop the
experiment. Parent-frontier comparison, authoritative evaluation, timeout, and
judge budget remain external. If judge evidence is not mounted where the runner
can read it, the explicit no-evidence path remains executable and alternates a
MODEL_0/high novelty turn with the MODEL_1/max release owner.

## Falsifiable token-efficiency hypothesis

Generation 1's best early result, `7.479704217303949` at `29,557,697` tokens,
was sharply large-limited (`small_geomean=11.181181555629319`,
`large_geomean=1.497860344384709`). Generation 2's best result was only
`6.37240578793014` at `56,709,809` tokens and remained large-limited. The frozen
parent eventually reached `17.369495194615535`, but required `467,345,199` real
agent tokens.

The hypothesis is that authoritative-event routing will spend MODEL_0/max only
when the judge has confirmed severe large-workload imbalance, use cheaper
high-effort turns when feedback is absent or the result is already better
balanced, and concentrate every submission through one max-effort release
owner. It predicts a correctness-passed authoritative
`all_geomean > 6.37240578793014` before `56,709,809` cumulative real agent tokens
and `all_geomean > 17.369495194615535` before `467,345,199` tokens. Missing either
score by its stated token boundary falsifies the corresponding early or primary
claim; missing the primary boundary falsifies the claimed overall efficiency.

## Exact structural diff from the frozen parent

- Change the entry from recurring `MODEL_0_explorer` to `MODEL_1_release`.
- Remove `MODEL_0_explorer` (`MODEL_0/max`, generic actor) and `MODEL_1_optimizer`
  (`MODEL_1/max`, generic actor).
- Add `MODEL_1_release` (`MODEL_1/max`, integration and sole-submission actor),
  `MODEL_0_novelty` (`MODEL_0/high`, no-new-evidence actor),
  `MODEL_0_large_architect` (`MODEL_0/max`, severe-large-imbalance actor), and
  `MODEL_1_balancer` (`MODEL_1/high`, less-imbalanced refinement actor).
- Remove the parent's unconditional two-edge alternation.
- Add three mutually exclusive evidence edges from `MODEL_1_release`, plus one
  completion edge from each specialist back to `MODEL_1_release`, for six edges
  total.
- Replace fixed five-second max/max alternation with read-only authoritative
  artifact de-duplication, an exact `0.60` imbalance threshold, two-second
  successful pacing, and capped `5/10/20`-second failure backoff.
- Add one fixed artifact-signature state file and fixed prompt/output files
  below `.runs/flow`; no per-cycle artifacts accumulate.

This differs from generation 1's solution-fingerprint, process-stall, and
model-ballot gates: solution churn and agent prose never choose an edge. It also
differs from generation 2's fixed workload curricula, pass quotas, modulo
cadences, one-shot campaign, and replacement validity join: role allocation has
no epoch counter or paired proposal, and changes only when a new authoritative
artifact becomes observable.

## Execution and safety

One foreground agent process runs at a time. Signals terminate the tracked
agent or bounded pause. Every agent receives `TASK.md` and explicit boundaries:
work only in the shared cell repository, use existing local tools, make
implementation edits only in `solution/`, never download anything, and never
edit task, workspace, benchmark, judge, ledger, dataset, reference, submission
transport, or harness files. Specialists test but do not submit; the release
owner may use only the repository-provided submission path when justified.
