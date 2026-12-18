# Subtractive rebuild oscillator

`lite-g008-c005-subtractive-rebuild-oscillator` tests whether a deliberate
contraction/reconstruction rhythm escapes the additive complexity bias of two
generic optimizers while retaining the frozen parent's full reasoning effort.

```text
MODEL_1/max invariant stripper (edit/test; no commit or submit)
    |
    | exact live shared repository, after process exit and bounded pacing
    v
MODEL_0/max specialization rebuilder (edit/test; sole commit/submit owner)
    |
    | exact live shared repository, after process exit and bounded pacing
    +------------------------------------------------------------> repeat
```

MODEL_1 begins every pair from the strongest supported incumbent. Its turn is
subtractive: identify the smallest set of invariants the required workload
really needs, merge redundant cases, simplify control and data movement, and
remove mechanisms whose complexity is not justified. It may make narrowly
necessary replacements, but it must test and restore a simplification that
loses correctness or measured performance. It leaves one coherent executable
live solution and cannot release it.

MODEL_0 then owns constructive specialization and release. It treats the exposed
invariants as a clean base, adds only workload-justified scheduling, layout,
dispatch, or specialization, tests across relevant shapes, and removes losing
experiments. It alone may commit or submit through repository-provided
mechanisms. No prose packet is transported: the live source and ordinary local
evidence are the complete handoff.

## Falsifiable token-efficiency hypothesis

The frozen parent reached authoritative `all_geomean 17.369495194615535` at
`467345199` cumulative real agent tokens. The strongest earlier child frontier
reached `7.71163654974875` at `60825682` tokens; generation 7's best child
reached `5.1591` and then `5.705814341729096` at `50083901` tokens, while its
replacement reached `5.1964` and then `5.459699230516782` at `33369513` tokens.

The hypothesis is that generic exploration/convergence tends to accumulate
special cases and preserve accidental structure. A mandatory max-effort
subtractive pass should expose simpler invariants and reduce the state MODEL_0
must understand; a max-effort reconstruction pass can then spend its tokens on
the few specializations that matter instead of repairing or extending stale
machinery. Because the graph uses exactly two max-effort fresh turns per pair
and no advisor, selector, snapshot, or concurrent lane, its coordination-token
profile is comparable to the frozen parent's max/max pair.

This makes two strict external predictions:

- a correctness-passed authoritative `all_geomean > 7.71163654974875` before
  `60825682` cumulative real MODEL_0/MODEL_1 session tokens; and
- a correctness-passed authoritative `all_geomean > 17.369495194615535` before
  `467345199` cumulative real agent tokens.

Reaching either token boundary without its corresponding strict improvement
falsifies that prediction. The mechanism claim is also falsified if none of the
first four completed MODEL_1 turns leaves a coherent tested solution with less
redundant implementation structure than it began with. Only external
authoritative ledger rows and external real-session token accounting satisfy
the score claims; local measurements, commits, output logs, and agent claims do
not.

## Exact structural diff from the frozen parent

- Change the entry from `MODEL_0_explorer` to `MODEL_1_invariant_stripper`.
- Remove generic `MODEL_0_explorer` (`MODEL_0`, max, actor) and generic
  `MODEL_1_optimizer` (`MODEL_1`, max, actor).
- Add `MODEL_1_invariant_stripper` (`MODEL_1`, max, actor), a subtractive live-state
  owner explicitly barred from commit and submission.
- Add `MODEL_0_specialization_rebuilder` (`MODEL_0`, max, actor), a constructive
  specialization owner with exclusive commit and submission authority.
- Remove edges `MODEL_0_explorer -> MODEL_1_optimizer` and `MODEL_1_optimizer ->
  MODEL_0_explorer`.
- Add the reversed role ring `MODEL_1_invariant_stripper ->
  MODEL_0_specialization_rebuilder -> MODEL_1_invariant_stripper`; both edges fire
  after the one foreground process exits with any status and bounded pacing
  completes.
- Retain max effort for both model families and fresh serialized invocations,
  but replace generic explore/optimize duties and shared release authority with
  explicit contraction/reconstruction duties and MODEL_0-only release authority.
- Replace the parent's fixed five-second sleeps with two seconds after success
  and capped `5/10/20`-second backoff after consecutive process failures. Keep
  only fixed overwrite-only prompt and output files and one tracked child PID.

The mutation does not route on source changes, stalls, ballots, workload
phases, quotas, model output, plan validity, score/frontier events, novelty,
elapsed service, reproducibility, verification debt, token pressure, submission
events, or any other quality proxy. It has no candidate fork, snapshot,
rollback, escrow, quarantine, lease, race, vote, resumed session, semantic
relay, asynchronous shadow, inline consultation, or concurrent writer. It does
not cohabit competing mechanisms. Its defining intervention is an in-place,
branch-free oscillation between subtractive and constructive ownership, with
the release role deliberately assigned to the opposite model from the frozen
parent's final convergence role.

## Execution and safety contract

The runner resolves the one shared cell Git repository and runs both actors
from it. Agents may inspect, edit, and test only through existing local
repository mechanisms and may intentionally change only `solution/` or other
paths explicitly permitted by TASK.md and repository instructions. MODEL_1 may
not commit or submit; MODEL_0 may do so only for a measured correctness-supported
candidate using the existing repository path.

The runner and generated prompts prohibit networking, downloads, installs,
detached/background processes, and manual edits to TASK.md, AGENTS.md,
workflow/workspace configuration, benchmark code or generated records, judge
code or state, ledgers, datasets, references, baselines, submission transport,
or evaluation harnesses. Repository-provided tests may create only their
ordinary local evidence. Workspace timeout, judge budget, correctness,
authoritative scoring, and token accounting remain external.
