# One-shot map, complementary-regime train

This candidate uses MODEL_0 once to build an architecture map, then amortizes that
cross-model reconnaissance over a fixed two-node MODEL_1 curriculum:

```text
MODEL_0_campaign_brief(high, read-only; once)
                    |
                    v
MODEL_1_large_regime(max) <--> MODEL_1_small_release(high)
```

The recurring actors do different jobs. The max-effort pass owns architectural
changes aimed at large workloads. The high-effort pass audits integration,
tunes small-workload dispatch and fast paths, and owns selective release. Both
reuse the same captured campaign brief and the shared repository state. No
solution fingerprint, model ballot, stall detector, or model-chosen route
controls execution.

## Falsifiable token-efficiency hypothesis

Generation 1's best candidate reached authoritative `all_geomean 7.479704` at
`29,557,697` real tokens, but its `large_geomean` was only `1.497860` while its
`small_geomean` was `11.181182`. The frozen parent eventually reached
`all_geomean 17.369495` at `467,345,199` tokens. The hypothesis is that a
one-time architecture map followed by mandatory, complementary large/small
optimization passes will prevent the repeated context rediscovery and
small-shape overfitting seen in the reactive generation-1 designs.

The primary prediction succeeds only if the workflow records a
correctness-passed authoritative `all_geomean > 17.369495194615535` before
consuming `467,345,199` cumulative real agent tokens. It is falsified otherwise.
The early mechanism check is also explicit: by `29,557,697` tokens it should
exceed `all_geomean 7.479704217303949` and `large_geomean 1.497860344384709`;
failure of either early inequality rejects the claimed rapid regime balancing,
even if a later result eventually beats the parent.

## Exact structural diff from the frozen parent

- Remove recurrent `MODEL_0_explorer` (`MODEL_0/max`, actor) and generic
  `MODEL_1_optimizer` (`MODEL_1/max`, actor).
- Add `MODEL_0_campaign_brief` (`MODEL_0/high`, read-only advisor) as a one-shot entry
  node whose captured output becomes a fixed campaign prior.
- Add `MODEL_1_large_regime` (`MODEL_1/max`, actor) as the large-workload
  architecture owner.
- Add `MODEL_1_small_release` (`MODEL_1/high`, actor) as the integration,
  small-workload tuning, and submission owner.
- Remove both unconditional parent edges, including the recurrent return to
  MODEL_0.
- Add a one-way bootstrap edge from the MODEL_0 advisor to the large-regime actor,
  then a deterministic two-edge MODEL_1-only cycle between the two complementary
  workload roles.
- Replace the parent's endless max/max cross-model alternation and fixed
  five-second sleeps with one MODEL_0/high session, a max/high MODEL_1 curriculum,
  at most two attempts per node, five-second failure backoff, and a two-second
  transition pause.

This is structurally different from all generation-1 proposals. Those designs
used solution-content gates, recurring low-cost triage ballots, or stall-triggered
rescue/reframe paths. This graph uses no progress branch at all: the schedule
itself guarantees alternating workload coverage, and its only non-recurrent
node amortizes diversity work across the entire run.

## Control and code-generation strategy

`run.sh` is a literal three-state dispatcher. Each completed state has exactly
the outgoing edge listed in `graph.yaml`; command failure changes only whether
the same node receives one bounded retry, never the graph route. Prompts are
compiled into one fixed `.runs/flow/current-node-prompt.md`. MODEL_0's one-time
stdout is atomically retained as `.runs/flow/MODEL_0-campaign-brief.md`, and both
MODEL_1 actors receive it as untrusted advice alongside `TASK.md`. Runtime files
are overwritten rather than accumulated.

At most one child process runs at a time. The signal trap terminates that child.
Agents may inspect the shared cell repo and may edit, test, commit, and submit
only through its existing mechanisms; implementation edits are confined to
`solution/`. Prompts prohibit network use and changes to tasks, workspace
configuration, benchmarks, judge state or code, datasets, ledgers, references,
baselines, and evaluation harnesses. Authoritative scoring and all budgets stay
outside the workflow.
