# Fixed-quota roadmap epochs

This candidate replaces the frozen parent's context-resetting `MODEL_0(max) ->
MODEL_1(max)` alternation with a six-invocation epoch:

```text
MODEL_0_map(high, read-only)
          |
          v
MODEL_1_pass(high, pass 1)
          |
MODEL_1_pass(high, pass 2)
          |
MODEL_1_pass(high, pass 3)
          v
MODEL_0_audit(low, read-only)
          |
          v
MODEL_1_closer(max) ------------------> fresh MODEL_0_map
```

The roadmap and audit outputs are overwritten in fixed files under `.runs/flow`
and injected into later prompts. The three `MODEL_1_pass` executions are separate
fresh sessions, but share the cell repo and one strategy map. Passes 1 and 2 may
edit and run local checks but are told not to spend an authoritative submission;
pass 3 may submit a clearly supported candidate, and the closer owns broad
verification and final submission. A missing or failed advisor output does not
stall the graph: the next actor is told to reason independently.

## Falsifiable token-efficiency hypothesis

Generation 1's fingerprint and ballot gates repeatedly paid for deciding whether
to escalate, while a file-content delta did not reveal whether a turn produced a
useful analysis, a regression, or a high-value direction. One reusable roadmap
followed by a fixed three-pass execution quota should amortize cross-model search,
reduce max-effort calls from every invocation to one in six, and give MODEL_1 enough
consecutive ownership to turn a strategy into a tuned multi-shape implementation.

The early-efficiency prediction is an authoritative, correctness-passed
`all_geomean > 7.479704217303949` by at most `29557697` cumulative real agent
tokens, improving generation 1's best point. The primary prediction is an
authoritative, correctness-passed `all_geomean > 17.369495194615535` before
`467345199` cumulative real agent tokens, beating the frozen parent's best score
at fewer tokens. Missing either threshold falsifies that corresponding prediction;
failure to satisfy the primary prediction falsifies the workflow's claimed
overall token efficiency.

## Exact structural diff from the frozen parent

- Remove `MODEL_0_explorer` (`MODEL_0`, max, generic actor) and `MODEL_1_optimizer`
  (`MODEL_1`, max, generic actor).
- Add `MODEL_0_map` (`MODEL_0`, high, read-only advisor), `MODEL_1_pass` (`MODEL_1`, high,
  numbered actor), `MODEL_0_audit` (`MODEL_0`, low, read-only advisor), and
  `MODEL_1_closer` (`MODEL_1`, max, actor).
- Remove unconditional edges `MODEL_0_explorer -> MODEL_1_optimizer` and
  `MODEL_1_optimizer -> MODEL_0_explorer`.
- Add `MODEL_0_map -> MODEL_1_pass`; a deterministic counter branch from
  `MODEL_1_pass -> MODEL_1_pass` after passes 1 and 2 or `MODEL_1_pass -> MODEL_0_audit`
  after pass 3; `MODEL_0_audit -> MODEL_1_closer`; and
  `MODEL_1_closer -> MODEL_0_map`.
- Replace per-turn max/max alternation with one high-effort map amortized over
  three MODEL_1/high implementation sessions, one MODEL_0/low audit, and one
  MODEL_1/max close.
- Replace generation 1's solution-fingerprint and model-ballot progress gates
  with a shell-owned integer quota. Exit status affects only a bounded pause;
  every failed node still follows its declared edge, so repeated CLI failure
  cannot create an unbounded retry subloop.

## Executable control and code-generation strategy

`run.sh` is a literal four-state dispatcher. `pass_index` is initialized to 1
after `MODEL_0_map`, incremented only after a completed `MODEL_1_pass`, and reset only
after `MODEL_1_closer`. Thus the only multi-edge node has complementary observable
conditions (`pass_index < 3` and `pass_index == 3`). Every graph cycle contains
six real agent invocations, at most one child process exists at a time, and
success/failure pauses are capped.

Prompts and captured advisor outputs use fixed `latest` files to prevent
per-epoch artifact growth. Agent prompts permit solution editing, testing,
committing, and submission only from the shared cell repo using existing local
commands. They prohibit network downloads and edits to the task, benchmark,
judge, ledger, dataset, workspace, submission transport, or harness. Workspace
timeout and judge limits remain external.

The online mutation and shell code generation use `MODEL_1` at high effort;
the operative prompt is `lite-evolution/generations/g002/mutation-prompt.md`.
