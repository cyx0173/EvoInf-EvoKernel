# Snapshot-lookahead speculative pipeline

This candidate pipelines cross-model discovery one epoch ahead of live
optimization:

```text
                         immutable solution snapshot
                                  |
                    +-------------+-------------+
                    |                           |
                    v                           v
       MODEL_1_live_optimizer(max)   MODEL_0_snapshot_lookahead(low)
       live repo; prior advice        frozen source; next advice
                    |                           |
                    +-------------+-------------+
                                  v
                      pipeline_join and publish
                                  |
                                  +------------> next snapshot fork
```

At each `snapshot_fork`, the shell creates one fixed tar archive of `solution/`
and prepares two prompts. MODEL_1/max reads the live shared repository and the
lookahead published after the previous epoch. MODEL_0/low reads `TASK.md` and the
immutable archive only; it cannot observe partial MODEL_1 edits and cannot edit,
test, commit, or submit. Both invocations then run concurrently. The join waits
for both tracked PIDs and atomically makes MODEL_0's captured output available to
the *next* MODEL_1 invocation. On MODEL_0 failure or empty output it publishes a
fixed unavailable sentinel. This is publication behavior, not a route: every
outcome takes the same join-to-fork edge.

Only `MODEL_1_live_optimizer` may change or evaluate the candidate and use the
repository-provided commit or submission path. Thus there is one writer in the
shared repo, no merge race, no competing worktree, and no judge-use quorum.
MODEL_0's snapshot is controller-owned, read-only evidence outside the live source;
the advisor may inspect archive members with local `tar` read commands but may
not extract into or act on the live repository.

## Falsifiable token-efficiency hypothesis

Generation 4's service-time fair queue showed that long, unfragmented actors can
reach authoritative `all_geomean=6.166100336690081` in `18,278,796` real tokens,
but its scheduling signal did not make the cross-model turn useful to the live
actor until a later serial handoff. The frozen parent eventually reached
`17.369495194615535` at `467,345,199` real tokens while paying for recurrent
MODEL_0/max and MODEL_1/max turns.

The hypothesis is that a one-epoch-lagged MODEL_0/low lookahead can preserve cheap
cross-model architectural diversity without interrupting MODEL_1/max convergence:
MODEL_1 continues useful live work while the next alternative is prepared from a
coherent snapshot. The early claim succeeds only if this flow records a
correctness-passed authoritative `all_geomean > 6.166100336690081` before
`18,278,796` cumulative real agent tokens. The primary claim succeeds only if it
records `all_geomean > 17.369495194615535` before `467,345,199` cumulative real
agent tokens. Reaching either token boundary without its strict score
improvement falsifies that claim. A mechanism check is that MODEL_0 accounts for
no more than 25% of cumulative real agent tokens through the first four
completed joins; exceeding that share falsifies the claimed cheap-lookahead
mechanism even if score later improves.

Only external authoritative ledger rows and real MODEL_0/MODEL_1 session-token
snapshots can satisfy these claims. Pipeline overlap is intended to improve
wall-clock utilization but never substitutes for token accounting.

## Exact structural diff from the frozen parent

- Change the entry from agent node `MODEL_0_explorer` to controller node
  `snapshot_fork`.
- Remove `MODEL_0_explorer` (`MODEL_0`, max, generic live-repo actor) and
  `MODEL_1_optimizer` (`MODEL_1`, max, generic alternating actor).
- Add `MODEL_1_live_optimizer` (`MODEL_1`, max), the sole live-repo writer,
  evaluator, committer, and submitter.
- Add `MODEL_0_snapshot_lookahead` (`MODEL_0`, low), a read-only advisor over one
  immutable source snapshot whose output is delayed by exactly one join.
- Add shell-only `snapshot_fork` and `pipeline_join` controller nodes. They run
  no agent or third backend.
- Remove parent edges `MODEL_0_explorer -> MODEL_1_optimizer` and
  `MODEL_1_optimizer -> MODEL_0_explorer`.
- Add two simultaneous fork edges, two wait-for-both join edges, and one
  unconditional publication edge back to the fork, exactly as declared in
  `graph.yaml`.
- Replace serial max/max alternation with bounded max/low overlap, one live
  writer, immutable lookahead input, fixed overwritten runtime artifacts,
  two-second all-success pacing, and capped `5/10/20`-second any-failure pacing.

This control hypothesis does not schedule by service time or engagement
duration. It has no solution-change/stall gate, route ballot, fixed workload
curriculum, pass quota, cadence, proposal-validity join, score or frontier
ratchet, tabu memory, continuation owner, checkpoint duel, reproducibility
handshake, concrete quorum, or verification-debt classifier. It does not choose
between roles at all: its structural mutation is bounded fork/join pipelining
with a deliberate one-epoch information delay.

## Execution and safety contract

`run.sh` resolves the shared Git repository at `./repo` in a normal KDA cell,
with a guarded current-directory fallback. It validates `solution/`, runs both
agents with the shared repo as their working directory, keeps controller files
under the cell's `.runs/flow`, and uses `.runs/MODEL_1` as `MODEL_1_HOME`. At most
two declared agents are live simultaneously. Signal traps terminate and reap
both, and a bounded pause begins only after the join.

Agents use only the fixed MODEL_0 and MODEL_1 mappings. They may use existing
local repository tools only as their role permits. Network downloads, installs,
detached processes, and edits to task or agent instructions, workflow/workspace
configuration, benchmark scripts or generated records, judge code or state,
ledgers, datasets, references, baselines, submission transport, and evaluation
harnesses are forbidden. The script never reads or writes judge or benchmark
records and never changes external budgets.
