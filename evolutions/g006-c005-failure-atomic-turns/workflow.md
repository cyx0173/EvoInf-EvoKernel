# Failure-atomic optimization turns

This workflow makes each model visit a transaction over `solution/`. A shell-only
checkpoint node archives the current solution before the agent starts. A zero
exit commits the live tree; a nonzero exit restores the exact pre-turn tree before
the other model runs. MODEL_0/high supplies architecture-level counterfactual work
without submitting, while MODEL_1/max integrates, verifies, and exclusively owns
release decisions.

The archive is crash recovery, not a speculative candidate. No model reads it,
no two candidates coexist, and no score or test result chooses between states.
The only branch predicate is the completed child process's integer exit status.
The controller never reads benchmark or judge artifacts and never modifies their
files. Normal repository-provided tests and submissions remain agent actions in
the shared cell repo; external infrastructure owns timeouts, token accounting,
authoritative scoring, and the judge budget.

## Falsifiable token-efficiency hypothesis

Replacing unconditional MODEL_0/max work with MODEL_0/high while preventing abnormal
turns from contaminating the next expensive context will reduce both exploration
cost and repair/reacquisition work. The primary prediction is a correctness-passed
authoritative `all_geomean` strictly above `7.71163654974875` by at most
`60,825,682` cumulative real agent tokens. The long-horizon prediction is a score
strictly above the frozen parent's `17.369495194615535` before `467,345,199`
cumulative real agent tokens. Reaching either token boundary without the stated
strict improvement falsifies that prediction. Independently, every nonzero actor
exit is expected to leave the next actor a `solution/` tree identical to the
corresponding pre-turn archive; any mismatch falsifies the transactional invariant.

## Exact structural diff from the frozen parent

- Replace `MODEL_0_explorer(MODEL_0,max,actor)` with
  `MODEL_0_transaction(MODEL_0,high,actor)`, specialize it for counterfactual
  implementation and testing, and remove its submission authority.
- Replace generic `MODEL_1_optimizer` with
  `MODEL_1_transaction(MODEL_1,max,actor)`, the integration and sole-release owner.
- Add six shell-only nodes: `checkpoint_MODEL_0`, `settle_MODEL_0`,
  `rollback_MODEL_0`, `checkpoint_MODEL_1`, `settle_MODEL_1`, and
  `rollback_MODEL_1`.
- Remove the two unconditional parent edges. Add ten edges that express archive
  creation, actor completion, zero-exit commit, nonzero-exit rollback, and the
  recurrent cross-model handoff.
- Replace the parent's unprotected live-state handoff with atomic, overwritten
  `solution/` archives. There is no score ratchet, content-change gate, ballot,
  workload router, fixed multi-pass curriculum, candidate duel, service-time
  allocator, verification funnel, stdout relay, session resume, or concurrent
  process pipeline.
- Replace fixed five-second sleeps with two seconds after success and bounded
  `5/10/20`-second failure backoff. Track one foreground PID, restore an open
  transaction during signal cleanup, and keep runtime files bounded.

## Execution semantics

The runner resolves the actual shared repository (`./repo` in a cell, or the
launch directory when it is itself the repo) and finds `TASK.md` at the cell or
repo root. It validates that `solution/` is a real directory, never a symlink.
Each checkpoint is written to a temporary tar archive and atomically renamed.
Rollback extracts to a staging directory, clears only the validated `solution/`
contents, copies back the archive, and closes the transaction.

Agent prompts forbid downloads, detached processes, and edits to task, workflow,
benchmark, judge, dataset, baseline, ledger, or harness state. Both agents may
use only existing repository mechanisms for inspection, testing, committing,
and submission. The controller captures only the latest stdout and transition,
does not feed stdout between agents, and launches exactly one model process at a
time.
