# p004: Fingerprint-gated effort escalation

This workflow replaces unconditional max/max alternation with observable progress gates.
Only one agent runs at a time, and every turn operates in the shared cell repository.

## Falsifiable token-efficiency hypothesis

Low-effort MODEL_0 turns can cheaply surface and implement enough diverse candidate directions
for max-effort MODEL_1 to spend its tokens on concrete exploitation. Reserving high-effort
recovery for turns that make no solution change should reduce repeated expensive context
rediscovery while a MODEL_0 reframe after a stalled deep turn should improve escape from local
optima.

The hypothesis passes only if p004 obtains an authoritative `all_geomean` strictly greater
than the frozen parent's best `17.369495194615535` before accumulating `467345199` real
agent tokens. It fails if it does not satisfy both inequalities. Correctness and scores come
only from the external authoritative judge; the flow never interprets local benchmarks as
authoritative.

## Exact structural diff from the frozen parent

- Remove `MODEL_0_explorer(MODEL_0,max)`, `MODEL_1_optimizer(MODEL_1,max)`, and their two unconditional
  alternating edges.
- Add `MODEL_0_probe(MODEL_0,low)`, `MODEL_1_exploit(MODEL_1,max)`,
  `MODEL_1_rescue(MODEL_1,high)`, and `MODEL_0_reframe(MODEL_0,high)`.
- Add six edges: probe-change to exploit, probe-stall to rescue, rescue to probe,
  exploit-change to probe, exploit-stall to reframe, and reframe to exploit.
- Replace the parent's fixed five-second sleeps with a bounded delay: two seconds after a
  successful process, and 5/10/20/30 seconds after consecutive process failures.
- Replace unconditional handoff with a deterministic predicate. `changed` means that the
  agent exited zero and the SHA-256 fingerprint of regular files under `solution/` differs
  before and after its turn. Nonzero exit or an equal fingerprint means `stalled`.

The max-effort MODEL_1 capability is retained but specialized as an exploitation role; the
parent's unconditional topology, MODEL_0 effort, role schedule, branching, and recovery
behavior are not retained under new labels.

## Executable state transitions

| Current node | Observable result | Next node |
| --- | --- | --- |
| `MODEL_0_probe` | zero exit and changed fingerprint | `MODEL_1_exploit` |
| `MODEL_0_probe` | otherwise | `MODEL_1_rescue` |
| `MODEL_1_rescue` | invocation exited | `MODEL_0_probe` |
| `MODEL_1_exploit` | zero exit and changed fingerprint | `MODEL_0_probe` |
| `MODEL_1_exploit` | otherwise | `MODEL_0_reframe` |
| `MODEL_0_reframe` | invocation exited | `MODEL_1_exploit` |

All four nodes are reachable. Each has an outgoing edge, each loop contains a real agent
invocation, and the runner keeps at most one agent process alive. The external workspace
timeout and judge budget remain the only stopping and submission-budget controls.

## Safety and audit behavior

The runner uses the frozen MODEL_0 and MODEL_1 command mappings exactly, with only
`low`, `high`, and `max` effort values. Prompts prohibit network access and edits to task,
workspace, benchmark, judge, ledger, dataset, reference, baseline, or harness files. Agents
may inspect, edit, test, commit, and submit only from the shared repository using existing
local tooling. Session evidence remains under `.runs/MODEL_1` and the existing MODEL_0 run
locations for external token accounting.
