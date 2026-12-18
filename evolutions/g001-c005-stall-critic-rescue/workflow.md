# Candidate p005: progress-gated rescue

## Design hypothesis

The frozen parent spends `max` effort on both agents in a mandatory alternation,
including MODEL_0 passes while the current implementation path is still yielding
changes. Candidate p005 keeps a `MODEL_1/high` actor on that productive fast path
and pays for cross-model critique plus `MODEL_1/max` only after an observable stall
or process failure.

The hypothesis is falsifiable: p005 should produce at least one authoritative,
correctness-passed submission above the frozen parent's token frontier at the
same cumulative real-agent-token budget, and should exceed the parent's final
`17.369495194615535` all-geomean before `467345199` cumulative agent tokens. If
both conditions are not met, the claimed token-efficiency improvement is
refuted.

## Execution

The entry node is `MODEL_1_sustain`. Before and after that node, `run.sh` computes
a SHA-256 fingerprint over the paths and contents of regular files below
`solution/`.

- Exit zero with a changed fingerprint takes the self-edge back to
  `MODEL_1_sustain`.
- A nonzero exit or unchanged fingerprint takes the edge to
  `MODEL_0_stall_critic`.
- The critic is read-only and writes its captured response to
  `.runs/flow/MODEL_0_stall_advice.md`.
- `MODEL_1_rescue` receives that response at `max` effort and then returns
  unconditionally to `MODEL_1_sustain`.

Only one child process exists at a time. Failures and unchanged rescue attempts
increase a bounded one-to-sixteen-second delay; demonstrated solution progress
resets it. Signals terminate the active child before the shell exits.

## Exact structural diff from the frozen parent

- Remove parent node `MODEL_0_explorer` (`MODEL_0/max`, actor).
- Remove parent node `MODEL_1_optimizer` (`MODEL_1/max`, actor).
- Add `MODEL_1_sustain` (`MODEL_1/high`, actor).
- Add `MODEL_0_stall_critic` (`MODEL_0/low`, read-only advisor).
- Add `MODEL_1_rescue` (`MODEL_1/max`, actor).
- Remove unconditional edge `MODEL_0_explorer -> MODEL_1_optimizer`.
- Remove unconditional edge `MODEL_1_optimizer -> MODEL_0_explorer`.
- Add the two complementary, deterministic edges from `MODEL_1_sustain`: changed
  solution plus zero exit loops to itself; unchanged solution or nonzero exit
  routes to `MODEL_0_stall_critic`.
- Add unconditional completion edge `MODEL_0_stall_critic -> MODEL_1_rescue`.
- Add unconditional completion edge `MODEL_1_rescue -> MODEL_1_sustain`.
- Replace the parent's fixed five-second delay after every agent with bounded
  backoff from one through sixteen seconds, reset by observed progress.

## Mutation prompt

Using the frozen parent graph and script, the frozen authoritative token
frontier, and `GENETIC_ALGORITHM_LITE.md`, design generation-1 candidate 5 as a
materially distinct executable graph that can improve authoritative
`dsa_attention` speedup with fewer or similar real agent tokens. Use only the
fixed MODEL_0 and MODEL_1 CLI mappings with `low`, `high`, or `max` effort;
make every branch deterministic and observable; preserve shared-repository and
evaluation safety; and generate the five auditable proposal artifacts.

## Code-generation prompt

Translate `graph.yaml` literally into `run.sh`. Implement all three nodes and
all four edges, the exact model and effort mappings, `.runs/MODEL_1` as
`MODEL_1_HOME`, optional provider environment loading, signal cleanup, bounded
backoff, serialized child execution, and runtime prompts stored only under
`.runs/flow`. Do not download anything or edit task, benchmark, judge, dataset,
ledger, or harness files.
