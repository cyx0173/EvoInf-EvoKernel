# Candidate 2: bounded tabu novelty routing

This workflow makes repeated experiment selection—not file churn—the control
signal. A cheap read-only MODEL_1 scout emits one fixed-schema experiment capsule.
The shell validates its syntax and checks the capsule's sanitized signature
against the last 32 signatures that received an actor turn:

```text
MODEL_1_novelty_scout (low, read-only)
        |
        | valid signature not in bounded memory
        v
MODEL_0_novel_trial (high) -----------------+
        |                                    |
        | failed / invalid / recent signature|
        v                                    |
MODEL_1_tabu_escape (max) -------------------+
                                             |
                                             v
                                  fresh MODEL_1 scout
```

The diagram's two actor paths are alternatives: only one runs after each scout.
The novelty check is literal shell state, not a model vote. A valid unseen
signature is inserted before the MODEL_0 turn, so a failed experiment is not
immediately rediscovered. The FIFO contains at most 32 sanitized signatures;
all other prompts, outputs, and transition records overwrite fixed files.

## Falsifiable token-efficiency hypothesis

The frozen parent needed `467345199` real agent tokens to reach authoritative
`all_geomean 17.369495194615535`. Earlier children either classified progress
from solution changes, repeatedly paid for routing advice, or continued fixed
role schedules even when a search neighborhood was exhausted. The hypothesis is
that one MODEL_1/low capsule followed normally by one MODEL_0/high implementation
turn will make exploration substantially cheaper, while bounded signature
memory prevents immediate rediscovery and reserves MODEL_1/max for observable
repetition or unusable scouting.

The primary claim succeeds only if a correctness-passed authoritative
submission has `all_geomean > 17.369495194615535` at fewer than `467345199`
cumulative real agent tokens. It is falsified when that token point is reached
without such a submission. The early claim succeeds only if the workflow beats
generation 2's best `all_geomean 6.37240578793014` by at most `56709809` real
tokens. The control mechanism additionally predicts that at least six of the
first eight completed scout visits take the unseen-signature MODEL_0/high edge;
fewer than six falsifies the claim that cheap capsules reliably supply novel
work instead of merely forcing max-effort escape.

## Deterministic branch contract

A valid capsule is exactly six newline-terminated lines, one per field:

```text
signature=<3-48 lowercase letters, digits, underscores, or hyphens>
bottleneck=<nonempty value>
change=<nonempty value>
check=<nonempty value>
risk=<nonempty value>
expected=<nonempty value>
```

The scout must exit zero, every field must occur exactly once, the signature
must match the closed character rule, and the file must contain exactly six
lines. The shell then uses an exact fixed-string lookup in
`.runs/flow/seen-signatures.txt`. Valid and absent takes the MODEL_0 edge; every
other observable outcome takes the MODEL_1 escape edge. Agent prose is never
evaluated as shell code. A signature is only a bounded anti-repetition key, not
a claim that the experiment is correct or fast.

## Exact structural diff from the frozen parent

- Change the entry from recurrent `MODEL_0_explorer` to
  `MODEL_1_novelty_scout` (`MODEL_1`, low, read-only advisor).
- Remove `MODEL_0_explorer` (`MODEL_0`, max, generic actor) and
  `MODEL_1_optimizer` (`MODEL_1`, max, generic actor).
- Add `MODEL_0_novel_trial` (`MODEL_0`, high, actor) for syntactically valid unseen
  experiments and `MODEL_1_tabu_escape` (`MODEL_1`, max, actor) for the exact
  repeat/invalid/failure complement.
- Remove the parent's unconditional `MODEL_0_explorer -> MODEL_1_optimizer` and
  `MODEL_1_optimizer -> MODEL_0_explorer` edges.
- Add two complementary edges from the scout and one completion edge from each
  actor back to the scout, exactly as declared in `graph.yaml`.
- Replace unconditional max/max alternation and fixed five-second sleeps with a
  low-plus-conditional-high/max loop, a 32-entry FIFO novelty memory, two-second
  success pacing, and capped 5/10/20-second failure backoff.
- Add no solution fingerprint, changed/unchanged or stall route, model-selected
  EXPLORE/REFINE ballot, fixed workload curriculum, pass quota, modulo cadence,
  campaign schedule, or paired-hypothesis validity join.

## Execution and safety

`run.sh` implements a three-state serialized dispatcher and tracks the one
foreground agent or pacing process for signal cleanup. The scout cannot edit,
test, or submit. Actors may edit implementation files only under `solution/`,
test and submit only with existing repository mechanisms, and must preserve the
strongest correct shared state. Every prompt prohibits network downloads,
detached processes, and edits to task, workflow, workspace, benchmark, judge,
ledger, dataset, reference, baseline, submission-transport, or harness files.
Workspace timeout, submission budget, and authoritative decisions remain
external.
