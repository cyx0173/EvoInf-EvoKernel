# Marginal-token-pressure handoffs

This workflow tests whether the frozen parent's unconditional `max`/`max`
alternation spends maximum reasoning after turns that have already consumed a
large marginal token allocation. It preserves strict cross-model handoff and a
single shared implementation line, but makes the effort of the destination
turn depend on the real session-token cost of the source turn.

## Falsifiable hypothesis

The primary hypothesis is that token-pressure handoffs will produce a
correctness-passed authoritative `all_geomean` strictly greater than
`17.369495194615535` before cumulative real agent usage reaches `467345199`
tokens. The short-horizon claim is that the flow will exceed generation 5's
best child score, `7.71163654974875`, before `60825682` cumulative real tokens.
Reaching either token boundary without its strict score improvement falsifies
that claim. Local benchmarks, session usage, transition receipts, commits, and
agent assertions cannot satisfy either claim.

The mechanism predicts that a six-million-token marginal envelope avoids
stacking two maximum-effort turns after an already expensive or failed turn,
while restoring maximum effort immediately after a bounded successful turn.
This should preserve the parent's useful MODEL_0/MODEL_1 diversity and spend fewer
tokens on state reacquisition and repair. It is mechanistically falsified if
the usage meter cannot deterministically classify completed turns from the
normal session JSONL, regardless of eventual score.

## Execution contract

The entry is `MODEL_0_max_architect`. Only one child process is live at a time.
MODEL_0 owns architecture experiments and local testing but never submits. MODEL_1
owns integration, correctness convergence, commits, and selective submission.
Both operate only in the shared cell repository.

Immediately before and after every invocation, fixed shell logic totals normal
MODEL_0 and MODEL_1 session JSONL usage. MODEL_0 accounting keeps the maximum usage
seen for each assistant message ID and sums input, cache-creation, cache-read,
and output tokens. MODEL_1 accounting sums the final cumulative `total_tokens`
for every segment, including a new segment if a file's counter resets. The
post-minus-pre value is the completed turn's marginal usage.

Every MODEL_0 node has exactly two outgoing edges:

- exit zero, valid increasing telemetry, and positive delta at most `6000000` goes to
  `MODEL_1_max_integrator`;
- the deterministic complement goes to `MODEL_1_high_integrator`.

Every MODEL_1 node uses the symmetric rule to choose `MODEL_0_max_architect` or
`MODEL_0_high_architect`. Thus the runner always alternates models and only effort
changes. Telemetry is a resource-pressure signal, not a correctness or quality
claim. Missing, malformed, zero-delta, or decreasing telemetry fails closed to `high`.

Process status affects the same closed classification and bounded pacing. A
successful turn receives a two-second pause. Consecutive failures use
`5`, `10`, then `20` seconds, capped at `20`. `INT`, `TERM`, `HUP`, and normal
exit terminate and reap the one tracked child. Workspace timeout, judge limits,
authoritative scoring, and evolutionary early stop remain external.

## Exact structural diff from the frozen parent

Removed nodes:

- `MODEL_0_explorer` (`MODEL_0`, `max`, generic actor)
- `MODEL_1_optimizer` (`MODEL_1`, `max`, generic actor)

Added nodes:

- `MODEL_0_max_architect` (`MODEL_0`, `max`, no-submit architecture actor)
- `MODEL_0_high_architect` (`MODEL_0`, `high`, pressure-limited architecture actor)
- `MODEL_1_max_integrator` (`MODEL_1`, `max`, integration/release actor)
- `MODEL_1_high_integrator` (`MODEL_1`, `high`, pressure-limited integration/release actor)

Removed edges:

- `MODEL_0_explorer -> MODEL_1_optimizer` on every process exit
- `MODEL_1_optimizer -> MODEL_0_explorer` on every process exit

Added edges:

- each MODEL_0 node goes to MODEL_1/max on a successful valid delta at most six
  million, otherwise to MODEL_1/high;
- each MODEL_1 node goes to MODEL_0/max on the same closed condition, otherwise to
  MODEL_0/high.

The parent has one unconditional two-node `max`/`max` ring. The child has a
four-node bipartite effort graph with eight token-pressure edges. It has no
content gate, fixed phase counter, evidence ratchet, continuation self-loop,
candidate competition, service-time queue, snapshot, asynchronous process,
semantic relay, persistent session, escrow, race, or rollback transaction.
