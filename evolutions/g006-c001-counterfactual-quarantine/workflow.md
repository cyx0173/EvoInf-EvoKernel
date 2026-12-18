# Counterfactual quarantine and selective transplant

This workflow separates architectural risk-taking from incumbent ownership:

```text
incumbent_capture
        |
        v
MODEL_0_quarantined_counterfactual (high; edits/tests disposable live copy)
        |
        v
rollback_publish (candidate quarantined; incumbent restored unconditionally)
        |
        v
MODEL_1_transplant_owner (max; selectively reimplements; sole submitter)
        |
        v
escrow_retire ----------------------------> next incumbent_capture
```

MODEL_0 receives a normal editable `solution/` inside the shared cell repository,
so it can run a genuine counterfactual implementation and existing local tests.
Before that turn, the controller has moved the incumbent into a fixed escrow slot
and cloned it back to `solution/`. After MODEL_0 exits with any status, the controller
moves the entire speculative tree to a fixed candidate path and restores the
incumbent. The MODEL_0 tree is therefore never silently accepted and never competes
in a shell-scored tournament.

MODEL_1/max then sees the restored live `solution/`, the quarantined candidate, and
a bounded file-level difference manifest. It must reason from concrete code, not
from captured model prose. It may selectively reimplement justified mechanisms,
discard unsafe ones, continue its own convergence work, test the live solution,
and use the repository-provided commit/submission path when warranted. The
candidate tree is inspection-only and is retired after the turn.

## Falsifiable token-efficiency hypothesis

Generation 5's best child reached authoritative `all_geomean=7.71163654974875`
at `60,825,682` real agent tokens, while the frozen parent reached
`17.369495194615535` at `467,345,199` tokens. Its snapshot lookahead made MODEL_0
cheap and concurrent but limited MODEL_0 to advice; the weaker semantic relays gave
both models live turns but directly inherited every predecessor edit.

The hypothesis is that high-effort MODEL_0 counterfactuals will expose architectural
ideas that prose-only advice misses, while unconditional rollback prevents weak
speculation from consuming MODEL_1's turn as repair work. MODEL_1/max can spend its
tokens transplanting only source-level mechanisms it can justify into a coherent
incumbent. The early claim succeeds only if a correctness-passed authoritative
artifact records `all_geomean > 7.71163654974875` before `60,825,682` cumulative
real agent tokens. The primary claim succeeds only if an artifact records
`all_geomean > 17.369495194615535` before `467,345,199` cumulative real agent
tokens. Reaching either token boundary without the corresponding strict score
improvement falsifies that claim.

Only the external authoritative ledger and real MODEL_0/MODEL_1 session-token
snapshots can satisfy these claims. Local tests, the manifest, and candidate
contents are workflow context only.

## Exact structural diff from the frozen parent

- Change the entry from `MODEL_0_explorer` to shell controller
  `incumbent_capture`.
- Remove parent nodes `MODEL_0_explorer` (`MODEL_0`, max, generic actor) and
  `MODEL_1_optimizer` (`MODEL_1`, max, generic actor).
- Add `MODEL_0_quarantined_counterfactual` (`MODEL_0`, high), a real implementation
  and testing actor over a disposable live copy with no commit or submission
  authority.
- Add `MODEL_1_transplant_owner` (`MODEL_1`, max), the only incumbent editor after
  rollback and the sole commit/submission owner.
- Add shell-only nodes `incumbent_capture`, `rollback_publish`, and
  `escrow_retire`. They run no model or third backend.
- Remove the parent's two unconditional direct handoff edges.
- Add the five serial edges declared in `graph.yaml`: capture to MODEL_0, MODEL_0 to
  rollback, rollback to MODEL_1, MODEL_1 to retirement, and retirement to capture.
- Replace direct shared-state alternation with one fixed transactional escrow,
  unconditional incumbent restoration, concrete-tree inspection, single-process
  execution, two-second all-success pacing, and capped `5/10/20`-second failure
  backoff.

This is not a generation-3 checkpoint duel: there is one speculative branch, no
second challenger, no certificate, no comparison, and no winner promotion. It is
not generation-5 snapshot lookahead or completion shadow: execution is serial,
MODEL_0 edits and tests, and MODEL_1 never advances concurrently with a frozen reader.
It carries no stdout semantic packet and resumes no session. It also has no
solution-change gate, model ballot, curriculum, cadence, validity join, ratchet,
router, continuation decision, service-time allocation, reproducibility vote,
elapsed threshold, quorum, or verification-debt classification. All statuses
take the same graph edges.

## Execution and safety contract

`run.sh` resolves the shared Git repository at `./repo` in a normal cell, with a
guarded current-directory fallback. Both agents run from that repository and
may act only through it. Escrow data lives at one fixed path under the shared
repository's `.runs/flow`; it is overwritten each cycle, so storage and process
growth are bounded. If the runner receives a signal while MODEL_0 owns the live
copy, it terminates and reaps the child and restores the saved incumbent. A
stale saved incumbent is similarly recovered on startup.

The controller never reads or edits benchmark, judge, ledger, task, dataset,
reference, or harness state. Agents may invoke only existing repository tools
allowed by their roles; they may not download, install, or start detached work.
Only the exact MODEL_0 and MODEL_1 CLI mappings are used. External control
retains workspace timeout, judge budget, authoritative scoring, and early stop.
