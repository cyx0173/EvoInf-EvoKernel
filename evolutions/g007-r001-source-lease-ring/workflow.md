# Source-lease negative-space ring

`lite-g007-r001-source-lease-ring` gives the two models complementary write
surfaces instead of another quality router or effort governor:

```text
lease_open (shell manifest)
        |
        v
MODEL_1_incumbent_owner (max; edit/test; sole commit/submit owner)
        |
        v
lease_publish (shell computes exact paths MODEL_1 changed)
        |
        v
MODEL_0_unleased_builder (high; leased paths read-only; edit/test elsewhere)
        |
        v
lease_settle (shell restores leased paths, retains unleased work) --+--> repeat
```

The controller captures `solution/` content and mode manifests immediately
before and after the MODEL_1 turn. Their exact path difference becomes a
one-turn lease. Before MODEL_0 starts, the controller writes one overwritten
recovery archive. MODEL_0 may inspect the whole live repository but is instructed
to implement only in unleased files or new narrowly scoped solution modules.
After MODEL_0 exits, the shell restores every leased path to its post-MODEL_1 state
and leaves all unleased changes in place for the next MODEL_1 owner. A violation
count is recorded for audit but cannot select a route.

This is source ownership, not candidate preservation: there is one live
solution, no alternative is scored or selected, and the recovery archive is
used only to enforce the already-declared path lease. Neither model output nor
file quality is parsed. Every outcome follows the same five-node ring.

## Falsifiable token-efficiency hypothesis

The frozen parent allows each max-effort actor to rewrite the complete state
left by the other, which can spend tokens rediscovering provenance and repairing
cross-model interference. A one-turn path lease should let MODEL_1/max preserve a
coherent incumbent while forcing MODEL_0/high diversity into modular negative
space. The next MODEL_1 turn can then adopt concrete isolated mechanisms without
first repairing speculative overwrites, while MODEL_0 costs less than the parent's
MODEL_0/max explorer.

The early claim is a correctness-passed authoritative `all_geomean` strictly
greater than `4.9017729666578775` before `35184373` cumulative real agent tokens.
The middle claim is strictly greater than `7.71163654974875` before `60825682`
tokens. The primary claim is strictly greater than the frozen parent's
`17.369495194615535` before `467345199` tokens. Reaching any token boundary
without its strict score improvement falsifies that claim. The mechanism claim
is independently falsified if more than one of the first four settled MODEL_0
turns modifies a leased path before restoration, or if none of those turns
leaves any unleased solution delta. Only external authoritative ledger rows and
real session-token accounting satisfy the score claims.

The four early-stopped marginal-token-pressure scores (`0.9350860143461343`,
`1.438237077856027`, `2.7980782553431407`, and `2.8852379934792447`) do not
control this workflow. It never reads session JSONL or changes effort from token
usage.

## Exact structural diff from the frozen parent

- Change the entry from `MODEL_0_explorer` to the shell-only `lease_open`.
- Remove `MODEL_0_explorer` (`MODEL_0`, max, generic shared-state actor) and
  `MODEL_1_optimizer` (`MODEL_1`, max, generic shared-state actor).
- Add `MODEL_1_incumbent_owner` (`MODEL_1`, max, incumbent integration and sole
  release actor) and `MODEL_0_unleased_builder` (`MODEL_0`, high, negative-space actor
  with no commit or submission authority).
- Add shell-only `lease_open`, `lease_publish`, and `lease_settle` nodes. They
  launch no backend and spend no agent tokens.
- Remove parent edges `MODEL_0_explorer -> MODEL_1_optimizer` and
  `MODEL_1_optimizer -> MODEL_0_explorer`, both conditioned only on process exit.
- Add the five-edge ring `lease_open -> MODEL_1_incumbent_owner -> lease_publish
  -> MODEL_0_unleased_builder -> lease_settle -> lease_open`; every condition is an
  observable file-write, process-exit, restoration, or bounded-pacing event.
- Reduce recurrent MODEL_0 effort from max to high; retain MODEL_1 at max and make it
  the only committer and submitter.
- Add deterministic pre/post manifests, a one-turn path lease, unconditional
  leased-path restoration, one overwritten receipt, serialized signal cleanup,
  two-second success pacing, and capped `5/10/20`-second failure backoff.

Unlike generations 1–6, this does not route on change/stall, model ballots,
fixed curricula or quotas, plan validity, novelty memory, local or authoritative
scores, workload imbalance, elapsed service, reproducibility, verification
debt, candidate tournaments, snapshot lookahead, asynchronous shadows,
semantic relays, resumed sessions, content sampling, preflight completion, or
failure status. Unlike the five initial generation-7 candidates, it does not
cohabit antithetic implementations, meter marginal tokens, interrupt an owner
for consultation, run live concurrent writers, or preempt at submission. Its
control variable is an enforced temporary write boundary over source paths.

## Runtime and safety contract

The runner resolves the KDA cell's single shared Git repository, runs each
agent from that repository, and keeps controller state only below
`.runs/flow`. It rejects symlinks under `solution/` before opening an epoch so a
lease cannot traverse outside the solution tree. Exactly one model process or
bounded pause is active. Signal cleanup terminates and reaps it and restores an
open lease before exit.

Agents use only repository-provided inspection, edit, test, commit, and
submission mechanisms, as their roles allow. They may not use the network,
download or install anything, start detached work, or edit task/workspace
configuration, benchmark code or records, judge state, ledgers, datasets,
references, baselines, submission transport, or evaluation harnesses.
Workspace timeout, judge budget, correctness, authoritative scoring, and token
accounting remain external.
