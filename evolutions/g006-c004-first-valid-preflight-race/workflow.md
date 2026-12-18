# First-valid preflight race

This workflow places a cancel-on-first-valid discovery race in front of one
deep live-repository owner:

```text
                         same unchanged shared repo
                                  |
                    +-------------+-------------+
                    |                           |
                    v                           v
         MODEL_0_preflight (low)     MODEL_1_preflight (low)
                    |                           |
                    +------ first valid --------+
                                  |
                      cancel and reap loser
                                  |
                 +----------------+----------------+
                 |                |                |
              MODEL_0 won      MODEL_1 won     neither valid
                 |                |                |
                 v                v                v
       MODEL_1_MODEL_0_seeded MODEL_1_self_seeded MODEL_1_unseeded
                 \                |                /
                  +---------------+---------------+
                                  |
                              next race
```

The two probes are independent read-only advisors. They start together against
the same current repository and cannot test, edit, commit, submit, inspect each
other, or read controller outputs. Each is asked for one seven-line capsule:

```text
KDA_PREFLIGHT_BEGIN
lens=MODEL_0|MODEL_1
bottleneck=<nonempty single line>
experiment=<nonempty single line>
check=<nonempty single line>
risk=<nonempty single line>
KDA_PREFLIGHT_END
```

The shell accepts a capsule only after zero process exit, exactly one marker
pair, the exact field order, nonempty values, the expected lens, seven lines,
and at most 4096 bytes. It polls the two tracked processes. A sole valid
completion wins immediately and the still-running peer is terminated and
reaped. If both are first observed complete at one polling boundary and both
are valid, MODEL_0 wins the declared tie. An invalid early completion does not win;
the controller waits for the other probe. Two invalid completions publish a
fixed fallback. Thus all race outcomes are observable and deterministic.

The selected capsule is untrusted orientation, not a vote or performance
certificate. Exactly one fresh MODEL_1/max actor then inspects the live repo,
independently validates the idea, implements and tests a complete optimization
turn, and alone may commit or submit. The three actor nodes make the winner and
fallback edges explicit, but use the same fixed MODEL_1 backend and max effort.

## Falsifiable token-efficiency hypothesis

Generation 5's best child used one MODEL_1/max live owner plus a MODEL_0/low
lookahead and reached `all_geomean=7.71163654974875` at `60,825,682` real
tokens, while the frozen parent reached `17.369495194615535` only at
`467,345,199` tokens. The proposed mechanism predicts that racing two cheap,
complementary current-state analyses and cancelling the loser will give each
deep MODEL_1 turn a concrete direction without paying for two complete advisors,
delayed advice, recurring context recovery, or a second live-repo writer.

The early claim succeeds only if a correctness-passed authoritative submission
has `all_geomean > 7.71163654974875` before `60,825,682` cumulative real agent
tokens. The primary claim succeeds only if one has
`all_geomean > 17.369495194615535` before `467,345,199` tokens. Reaching either
token boundary without its strict score improvement falsifies that claim. The
mechanism is independently falsified if fewer than three of the first four
completed races select a valid capsule before both probe processes have fully
completed. Only external authoritative records and real session-token
accounting evaluate score and token claims.

## Exact structural diff from the frozen parent

- Change entry `MODEL_0_explorer` to shell controller `preflight_fork`.
- Remove recurrent `MODEL_0_explorer` (`MODEL_0/max`, generic live actor) and
  `MODEL_1_optimizer` (`MODEL_1/max`, generic alternating actor).
- Add `MODEL_0_preflight` (`MODEL_0/low`, read-only architecture advisor) and
  `MODEL_1_preflight` (`MODEL_1/low`, read-only implementation advisor), dispatched
  simultaneously from the same unchanged repo.
- Add shell controller `race_settle`, which selects the first valid completion,
  cancels and reaps a still-running loser, uses MODEL_0 priority for the defined
  same-poll tie, and produces a fallback only after two invalid completions.
- Add three explicit MODEL_1/max actor nodes: `MODEL_1_MODEL_0_seeded`,
  `MODEL_1_self_seeded`, and `MODEL_1_unseeded`. Exactly one runs per epoch, selected
  solely by winner identity or the exhaustive invalid fallback.
- Remove the parent's two unconditional alternating edges. Add two simultaneous
  fork edges, two race-settlement edges, three mutually exclusive settlement
  edges, and three actor-completion edges back to the fork.
- Replace serial max/max alternation and fixed sleeps with bounded two-probe
  concurrency, early loser cancellation, one live writer, fixed overwritten
  capsule/output files, 200 ms settlement polling, two-second success pacing,
  and capped `5/10/20`-second failure pacing.

This is structurally different from generation 5's snapshot lookahead and
completion shadow: no probe overlaps live editing, no snapshot exists, advice
is not delayed, the controller does not wait for both after a winner, and no
probe survives across actor turns. It is not a bounded semantic relay or
persistent-context braid because no text or session carries into the next
epoch. It is also not an earlier validity join: paired evidence is never joined
or fused; the first usable result ends the race and the peer is discarded.

## Execution and safety contract

`run.sh` resolves the shared repo as `repo/` below the cell root, with a guarded
fallback when launched directly in the Git worktree. Controller state stays in
fixed files below the cell's `.runs/flow`, and `.runs/MODEL_1` is `MODEL_1_HOME`.
At most two read-only probes or one editing actor exist. Signal handlers
terminate and reap both probe PIDs, the actor PID, and any bounded pause.

All agent calls use only MODEL_0 and MODEL_1 with allowed efforts. Agents
work only through the shared cell repo and existing local mechanisms. Prompts
forbid downloads, installs, detached processes, and edits to task/instruction
files, workflow/workspace configuration, benchmark or judge machinery and
records, ledgers, datasets, references, baselines, submission transport, and
evaluation harnesses. The controller reads no benchmark, judge, or ledger
state; workspace timeout and judge budget remain external.
