# Persistent context braid

This candidate tests a control variable that none of the first four generations
used: whether each model begins from a fresh conversation on every visit. It
creates one durable campaign context per model and then resumes the exact two
contexts around the shared repository:

```text
MODEL_1_context_seed (fresh MODEL_1/max)
  -> MODEL_0_context_seed (fresh MODEL_0/high)
  -> MODEL_1_context_resume (same MODEL_1 session)
  -> MODEL_0_context_resume (same MODEL_0 session)
  -> MODEL_1_context_resume -> ...
```

The two seed nodes are a reachable acyclic prefix. The two resume nodes form the
only recurrent component. Every edge is selected solely after the foreground
process exits; exit status changes bounded pacing but never changes the next
role. Every traversal launches a real agent turn, so the cycle has no empty
self-loop. MODEL_1's session ID is read from its own newly persisted session
metadata, and MODEL_0 receives a newly generated UUID; both are stored in fixed
files below `.runs/flow` and reused explicitly. A restart creates a new pair of
campaigns rather than ambiguously attaching to an old one.

The initial prompts carry TASK.md and establish model-specific campaign maps.
Recurrent prompts are deliberately compact: each model already retains its own
task context, hypotheses, failed experiments, and rationale, and needs only to
reconcile concrete changes made by the other model in the shared repository.
The repository, rather than copied candidates or reviewer ballots, is the
cross-model handoff.

## Falsifiable token-efficiency hypothesis

Fresh turns repeatedly spend input and reasoning tokens rediscovering the task,
incumbent structure, rejected ideas, and the reason the last experiment was
chosen. Two exact-session campaign threads should amortize that acquisition,
reduce repeated broad exploration, and let MODEL_1/max sustain low-level
convergence while MODEL_0/high retains a distinct architectural search history.

The early prediction is a correctness-passed authoritative
`all_geomean > 6.166100336690081` before `18278796` cumulative real agent tokens,
strictly improving generation 4's best child at its best-token point. The next
prediction is `all_geomean > 7.479704217303949` before `29557697` tokens. The
primary prediction is `all_geomean > 17.369495194615535` before `467345199`
tokens. Reaching a stated token boundary without its strict score improvement
falsifies that claim. The mechanism is also falsified if session evidence does
not show exactly one recurrent session ID per model receiving multiple turns;
all scores and token counts come only from external authoritative and real
session accounting.

## Exact structural diff from the frozen parent

- Replace entry `MODEL_0_explorer` with `MODEL_1_context_seed`.
- Remove `MODEL_0_explorer` (`MODEL_0/max`, fresh generic actor) and
  `MODEL_1_optimizer` (`MODEL_1/max`, fresh generic actor).
- Add an acyclic bootstrap pair:
  `MODEL_1_context_seed` (`MODEL_1/max`, fresh named actor) followed by
  `MODEL_0_context_seed` (`MODEL_0/high`, fresh named actor).
- Add a recurrent pair: `MODEL_1_context_resume` (`MODEL_1/max`, exact-session
  resume actor) and `MODEL_0_context_resume` (`MODEL_0/high`, exact-session resume
  actor).
- Remove the parent's two unconditional fresh-session edges. Add
  `MODEL_1_context_seed -> MODEL_0_context_seed -> MODEL_1_context_resume`, then the
  recurrent edges `MODEL_1_context_resume -> MODEL_0_context_resume` and
  `MODEL_0_context_resume -> MODEL_1_context_resume`.
- Change MODEL_0 effort from max to high. Retain MODEL_1 max.
- Replace repeated full TASK.md injection with full seed prompts and compact
  resume prompts. Persist only two session IDs and one latest transition; use
  serialized execution, signal cleanup, and bounded `2/5/10/20`-second pacing.

This is materially different from generation 3's single-owner continuation:
both allowed models remain recurrent actors, and each preserves a separate
model-native reasoning history. No score, benchmark row, solution fingerprint,
elapsed-time threshold, service balance, ballot, schema, fixed multi-pass quota,
or validity certificate selects an edge. It therefore does not recreate the
earlier gates/routes, multi-stage curricula, quota or modulo cadences, ratchets,
routers, duels, or generation 4 release and allocation mechanisms. The simple
one-to-one cross-model handoff is deliberately retained from the frozen parent
so the causal mutation is conversation lifetime, not another allocation policy.

## Execution and safety contract

The runner resolves `repo/` beneath the cell root, with a guarded fallback when
the launch directory is itself the repository, and executes every agent from
that shared repo. It creates controller artifacts only below the cell's
`.runs/`, keeps `.runs/MODEL_1` as `MODEL_1_HOME`, optionally imports
`.runs/MODEL_0/provider.env`, and never reads or writes benchmark or judge state
for control.

Only one foreground agent or bounded pause runs at a time. Signal traps stop the
tracked child. Prompts require agents to use existing repository-provided edit,
test, commit, and submission paths; forbid network downloads and detached
processes; and forbid edits to task/instruction files, workflow/workspace
configuration, benchmarks, judge state, ledgers, datasets, references,
baselines, submission transport, or evaluation harnesses. Workspace timeout,
judge budget, authoritative evaluation, and token accounting remain external.
