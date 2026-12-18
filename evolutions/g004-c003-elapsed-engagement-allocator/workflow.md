# Elapsed-engagement effort allocator

This candidate uses completed agent duration as a deliberately narrow control
signal:

```text
                                      exit=0 and elapsed >= 300s
                                  +--------------------------------> MODEL_1_deep_integration(max) --+
                                  |                                                               |
MODEL_0_bounded_experiment(high) --+                                                              +--> MODEL_0
                                  |                                                               |
                                  +-- exit!=0 or elapsed < 300s --> MODEL_1_fast_reassessment(high) -+
```

The shell times only the foreground MODEL_0 invocation using the host's monotonic
uptime clock, with a validated wall-clock fallback. The two conditions are an
exact complement. Duration is not called a performance measurement: it is used
only to decide whether the next MODEL_1 actor receives `max` or `high` reasoning
effort. Both MODEL_1 paths inspect and test the real shared state before deciding
whether to keep, repair, replace, commit, or submit it.

This avoids the concrete generation-3 benchmark-path defect because the
controller does not read a local benchmark file at all. Agents may invoke the
repository's sanctioned checks, which will naturally write evidence at the
repository's own paths, but no workflow edge parses that evidence.

## Falsifiable token-efficiency hypothesis

The frozen parent paid for MODEL_0/max and MODEL_1/max on every pair of turns and
first reached authoritative `all_geomean=17.369495194615535` at `467345199`
real agent tokens. Prior children added content gates, ballots, curricula,
ratchets, feedback routers, single ownership, or checkpoint tournaments, but
none beat that score.

The hypothesis is that MODEL_0/high is sufficient to create concrete architectural
candidates, while measured engagement is a zero-agent-token signal for deciding
how much MODEL_1 effort to spend. Sustained successful MODEL_0 turns receive
MODEL_1/max integration; short or failed turns receive MODEL_1/high reassessment.
This should retain a deep convergence path while making each normal pair cheaper
than the parent's max/max pair.

The primary claim succeeds only if a correctness-passed authoritative submission
has `all_geomean > 17.369495194615535` before `467345199` cumulative real agent
tokens; reaching that token count without the strict improvement falsifies it.
The early-efficiency claim is independently falsified if the workflow does not
exceed generation 1's `all_geomean=7.479704217303949` by `29557697` real agent
tokens. The allocation mechanism predicts that both duration edges occur within
the first eight completed MODEL_0 visits; if either edge is never observed, the
300-second discriminator is not providing the claimed elastic allocation.

Only external authoritative ledger rows and real session-token snapshots can
satisfy the score/token claims.

## Exact structural diff from the frozen parent

- Change the entry from `MODEL_0_explorer` to `MODEL_0_bounded_experiment`.
- Remove `MODEL_0_explorer` (`MODEL_0/max`, generic actor) and `MODEL_1_optimizer`
  (`MODEL_1/max`, generic actor).
- Add `MODEL_0_bounded_experiment` (`MODEL_0/high`, experiment actor, no commit or
  submission), `MODEL_1_deep_integration` (`MODEL_1/max`, integration/release
  actor), and `MODEL_1_fast_reassessment` (`MODEL_1/high`, reassessment/release
  actor).
- Remove the parent's two unconditional alternating edges.
- Add two mutually exclusive and exhaustive duration/status edges from MODEL_0,
  plus one process-completion edge from each MODEL_1 node back to MODEL_0.
- Replace unconditional max/max allocation with high-plus-elastic-high/max
  allocation. No advisor, ballot, solution digest, benchmark or ledger parser,
  fixed role counter, historical memory, incumbent snapshot, or model-selected
  route is introduced.
- Replace fixed five-second pauses with two seconds after successful processes
  and capped `5/10/20`-second pauses after consecutive failures.
- Resolve the shared repo as `repo/` in the KDA cell layout, with a validated
  current-directory fallback, and run every agent with that repo as its working
  directory.

## Execution and safety contract

`run.sh` is a literal three-state dispatcher. Every visit runs one complete
agent invocation, all nodes are reachable, and every node has an outgoing edge.
Only one agent or bounded pause is active. Signal handling terminates that
process and fixed files under `.runs/flow` prevent per-cycle artifact growth.

Agents receive `TASK.md` in their prompts and operate only in the resolved
shared cell repo. Intentional implementation edits are confined to `solution/`.
They may use only existing local test, profiling, commit, and submission paths.
MODEL_0 never commits or submits; either MODEL_1 node may make at most one justified
submission per visit. Prompts forbid network downloads, detached work, and
edits to task, workflow, workspace, benchmark or judge machinery and records,
ledgers, datasets, references, baselines, or submission transport. Workspace
timeout, judge budget, authoritative scoring, and token accounting remain
external.
