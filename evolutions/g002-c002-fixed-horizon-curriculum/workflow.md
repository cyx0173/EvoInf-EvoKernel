# Fixed-horizon architecture curriculum

This candidate tests a different control hypothesis from generation 1. All five
prior proposals used a content-change, stall, failure, or route-ballot gate to
decide when to switch roles or escalate effort. Here, role allocation is a fixed
curriculum:

```text
MODEL_0_architect(high)
        |
        v
MODEL_1_integrator(max)
        |
        v
MODEL_1_refiner(high, pass 1)
        |
        v
MODEL_1_refiner(high, pass 2)
        |
        v
MODEL_1_refiner(high, pass 3)
        |
        v
MODEL_0_retrospective(low, read-only) -- saved note --> next macrocycle
```

The three refiner calls deliberately stay on one implementation line while
rotating their emphasis: correctness and coverage, memory behavior, then
scheduling and specialization. The shell owns the pass counter. It is initialized
to 1 after integration, incremented after passes 1 and 2, and routes to the
retrospective after pass 3. Thus the self-edge invokes real work and has a hard
three-pass bound. Agent exit status affects only a capped delay; it cannot create
retries or process growth.

The retrospective is captured in `.runs/flow/latest_retrospective.md` and shown
to the next architect. It is advice, not a ballot, and never controls an edge.
Every actor works in the one shared cell repo, confines implementation edits to
`solution/`, and may test or submit only through repository-provided mechanisms.
The retrospective is read-only. No node may modify task, benchmark, judge,
dataset, ledger, submission, or harness files, and no node may download from the
network.

## Evidence and falsifiable token-efficiency hypothesis

Generation 1's best variant rose through seven correctness-passed authoritative
submissions from `0.816670` to `7.479704` by `29,557,697` real tokens, suggesting
that continued refinement produced more value than frequent stall classification.
Nevertheless, no generation-1 gate reached the frozen parent's overall best of
`17.369495194615535`, obtained at `467,345,199` real tokens. The parent also paid
for MODEL_0/max and MODEL_1/max after every handoff.

The hypothesis is that one MODEL_0/high architecture turn followed by a long,
role-indexed MODEL_1 exploitation horizon will reduce context switching and replace
most max-effort turns with high-effort turns, while the low-cost retrospective
prevents successive macrocycles from blindly repeating a direction. It succeeds
only if a correctness-passed authoritative submission has
`all_geomean > 17.369495194615535` at fewer than `467,345,199` cumulative real
agent tokens. It is falsified if the flow reaches that token count without such a
submission. As an early efficiency diagnostic, exceeding generation 1's
`7.479704217303949` by `29,557,697` tokens supports the mechanism but does not by
itself satisfy the primary hypothesis.

## Exact structural diff from the frozen parent

- Remove `MODEL_0_explorer` (`MODEL_0/max`, generic actor) and `MODEL_1_optimizer`
  (`MODEL_1/max`, generic actor).
- Add `MODEL_0_architect` (`MODEL_0/high`, macrocycle architecture actor),
  `MODEL_1_integrator` (`MODEL_1/max`, integration actor), `MODEL_1_refiner`
  (`MODEL_1/high`, indexed exploitation actor), and `MODEL_0_retrospective`
  (`MODEL_0/low`, read-only advisor).
- Remove the two unconditional parent edges
  `MODEL_0_explorer -> MODEL_1_optimizer` and
  `MODEL_1_optimizer -> MODEL_0_explorer`.
- Add `MODEL_0_architect -> MODEL_1_integrator`,
  `MODEL_1_integrator -> MODEL_1_refiner`, the bounded real-work
  `MODEL_1_refiner -> MODEL_1_refiner` edge for completed pass 1 or 2,
  `MODEL_1_refiner -> MODEL_0_retrospective` for completed pass 3, and
  `MODEL_0_retrospective -> MODEL_0_architect`.
- Replace max/max alternation and fixed five-second sleeps with a deterministic
  six-call macrocycle and success/failure-aware backoff capped at 40 seconds.
- Add a fixed-size retrospective handoff file. It informs the next architecture
  turn but cannot route control.

## Code-generation strategy

`run.sh` is a literal single-process state machine. One dispatcher contains the
only four allowed command mappings, the refiner prompt receives the shell-owned
integer pass, and all transitions are computed in one `case` statement. Runtime
prompts and the latest retrospective use fixed paths under `.runs/flow`; no
agent-controlled text is evaluated as shell. INT, TERM, and HUP terminate the
tracked child, and every wait or delay is serialized.
