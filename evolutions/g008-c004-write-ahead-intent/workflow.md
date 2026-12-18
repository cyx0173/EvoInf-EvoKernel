# Write-ahead intent alignment

The frozen parent alternates generic MODEL_0/max and MODEL_1/max actors. This
candidate instead makes each MODEL_0 experiment begin with a small, observable
write-ahead contract. MODEL_0/high may inspect and test the shared repository
freely, but before its first `solution/` edit it must atomically declare one
hypothesis ID and one to eight exact solution paths, then wait for the shell's
fixed `ALLOW` or `DENY` receipt. After `ALLOW`, it implements and tests that one
experiment without committing or submitting.

The shell captures content-and-mode manifests before and after MODEL_0. It does not
interpret source, scores, model prose, tests, or benchmark results. A turn is
`ALIGNED` exactly when MODEL_0 exits zero, the declaration was admitted, at least
one solution path changed, and the changed-path set is a subset of the declared
set. That route receives one MODEL_1/max integration and release turn. The closed
complement receives MODEL_1/high containment: MODEL_1 repairs malformed, failed,
empty, or unexpectedly broad work while preserving any useful mechanism it can
validate. MODEL_1 is the only committer and submitter on both routes.

This is not a source lease. No path is locked, hidden, restored, or reserved
from either model, and the shell never rolls back MODEL_0. It is also not a
solution-progress gate: changing more files, changing fewer bytes, or producing
a better local score cannot select max effort. The only max-effort predicate is
whether the implementation stayed inside its own predeclared experimental
surface. The fixed intent, admission, changed-path, output, and transition files
are overwritten rather than accumulated.

## Falsifiable token-efficiency hypothesis

Unbounded exploratory turns can leave broad, internally inconsistent edits
that force the next maximum-effort model to spend tokens reconstructing intent
and separating one useful mechanism from incidental churn. A predeclared edit
surface should make high-effort MODEL_0 turns narrower and make each MODEL_1/max turn
start with a concrete, falsifiable mechanism. Reserving MODEL_1/high for the
deterministic misalignment complement should avoid paying maximum reasoning
cost to recover malformed experiments.

The short-horizon prediction is a correctness-passed authoritative
`all_geomean > 7.71163654974875` before cumulative real MODEL_0 and MODEL_1 session
tokens reach `60825682`. The primary prediction is authoritative
`all_geomean > 17.369495194615535` before `467345199` real agent tokens. Reaching
either token boundary without the corresponding strict improvement falsifies
that claim. The coordination mechanism is separately falsified if fewer than
three of the first four completed MODEL_0 turns are classified `ALIGNED`.
Admission receipts, local tests, commits, and controller path counts cannot
satisfy either speedup claim.

## Exact structural diff from the frozen parent

- Change the entry from `MODEL_0_explorer` to shell controller `epoch_open`.
- Remove `MODEL_0_explorer` (`MODEL_0/max`, generic actor) and `MODEL_1_optimizer`
  (`MODEL_1/max`, generic actor).
- Add `MODEL_0_write_ahead_explorer` (`MODEL_0/high`, intent-bounded architecture
  actor without commit or submission authority).
- Add controller nodes `epoch_open`, `intent_settle`, and `epoch_close`.
- Add `MODEL_1_aligned_integrator` (`MODEL_1/max`, deep integration and sole-release
  actor) and `MODEL_1_containment_integrator` (`MODEL_1/high`, contract-containment
  and sole-release actor).
- Remove unconditional edges `MODEL_0_explorer -> MODEL_1_optimizer` and
  `MODEL_1_optimizer -> MODEL_0_explorer`.
- Add the seven edges shown in `graph.yaml`: open to MODEL_0, MODEL_0 to settlement,
  a total two-way alignment split, each MODEL_1 route to close, and close to open.
- Reduce recurring MODEL_0 effort from max to high. Retain MODEL_1/max only for an
  admitted nonempty path-aligned delta and use MODEL_1/high on the exact
  complement.
- Replace fixed five-second alternation with one tracked foreground model, a
  bounded 300-second declaration window, two-second success pacing, and capped
  5/10/20-second failure backoff.

The new control state is a write-ahead contract, not any generation 1–7 family:
it does not route on changed-versus-unchanged content, stalls, votes, fixed
curricula, quotas, score/frontier ratchets, workload imbalance, tabu novelty,
elapsed service, reproducibility, candidate review, verification debt,
snapshots, relays, persistent sessions, candidate copies, races, rollback,
content sampling, antithetic cohabitation, token pressure, inline consultation,
live concurrent writers, submission events, or negative-space leases.

## Execution and safety contract

`run.sh` resolves the cell's one shared Git repository and executes every model
there. It uses only MODEL_0 and MODEL_1 with the declared allowed efforts,
exports the cell's `.runs/MODEL_1` directory as `MODEL_1_HOME`, and optionally
sources `.runs/MODEL_0/provider.env`. At most one model process is active. Signal
handlers terminate and reap it and any tracked pacing process.

Prompts prohibit network use, downloads, package installation, detached work,
and manual edits to tasks, workflow/workspace configuration, benchmarks,
judges, ledgers, datasets, references, baselines, submission transport, or
harnesses. The shell reads only `TASK.md`, controller files, and `solution/`
path/content/mode metadata. It never reads or writes benchmark or judge state,
never modifies the live solution, and never changes external timeout or judge
budgets.
