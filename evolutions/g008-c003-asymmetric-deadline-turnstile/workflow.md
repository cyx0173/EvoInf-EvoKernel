# g008-c003: Asymmetric deadline turnstile

This workflow tests whether hard process quanta improve the useful-work density of
the frozen parent's long, unconstrained max/max turns. It is a serialized live-repo
loop with no quality-dependent routing:

1. `MODEL_1_convergence_quantum` runs `MODEL_1` at max effort for at most 900
   seconds. It owns integration, commits, and selective submission.
2. `settle_MODEL_1_quantum` records natural exit versus deadline termination and
   performs bounded pacing.
3. `MODEL_0_discontinuity_quantum` runs `MODEL_0` at high effort for at most 480
   seconds. It implements and tests one bounded counterfactual but cannot commit or
   submit.
4. `settle_MODEL_0_quantum` records the outcome, paces, and returns to MODEL_1.

The live solution is retained on every outcome. There are no snapshots, alternate
candidate trees, automatic reverts, or concurrent writers. Agents are warned about
their deadlines and must keep source coherent at natural checkpoints. GNU `timeout`
enforces each quantum with `TERM`, a 15-second grace period, and then `KILL` if
needed. At most one timeout wrapper and one model process exist at once.

## Falsifiable token-efficiency hypothesis

Bounding context lifetime while giving the convergence owner almost twice the wall
time of the discontinuity actor will prevent long speculative monologues and force
frequent cross-model inspection of concrete state without spending tokens on
advisors or route selection. The short-horizon claim is a correctness-passed
authoritative `all_geomean` strictly above `7.71163654974875` before `60,825,682`
cumulative real MODEL_0/MODEL_1 tokens. The parent-level claim is a score strictly
above `17.369495194615535` before `467,345,199` cumulative real tokens. Reaching
either token boundary without the corresponding strict improvement falsifies that
claim. The mechanism is also falsified if any of the first six deadline-terminated
turns leaves the shared solution unable to begin the next actor's repository checks.

Deadline receipts, local benchmark results, commits, and model claims do not satisfy
the score claims; only the external correctness-passed authoritative ledger does.

## Exact structural diff from the frozen parent

- Remove `MODEL_0_explorer:MODEL_0/max` and `MODEL_1_optimizer:MODEL_1/max`.
- Add `MODEL_1_convergence_quantum:MODEL_1/max/actor` with a 900-second enforced
  deadline and sole release authority.
- Add `settle_MODEL_1_quantum:controller` for outcome recording and bounded pacing.
- Add `MODEL_0_discontinuity_quantum:MODEL_0/high/actor` with a 480-second enforced
  deadline and no commit/submission authority.
- Add `settle_MODEL_0_quantum:controller` for outcome recording and bounded pacing.
- Remove the two unconditional process-exit edges of the parent.
- Add the four-edge ring declared in `graph.yaml`; deadline versus natural exit is
  recorded but never selects a different edge.
- Replace unlimited model-call lifetime and fixed five-second sleeps with asymmetric
  hard quanta, 15-second termination grace, two-second normal pacing, and capped
  5/10/20-second failure backoff.

This is not a variation of the prior elapsed allocator: elapsed time is not measured
after completion to choose max versus high. It is not the prior service-time queue:
there is no cumulative accounting or lane selection. It is not the generation-7
submission-synchronous baton: judge feedback is neither listed nor read, and a
submission has no effect on the node boundary.

## Runtime and safety

`run.sh` resolves the cell's single shared Git repository, runs every agent from that
repository, and writes controller state only under the cell's `.runs/flow`. It uses
the required fixed CLI mappings, `.runs/MODEL_1` as `MODEL_1_HOME`, and optionally loads
`.runs/MODEL_0/provider.env`. Signal handlers terminate and reap the active bounded
invocation. Prompts forbid network access, downloads, dependency installation,
detached processes, and manual edits to tasks, benchmark or judge state, ledgers,
datasets, references, submission transport, and evaluation harnesses. Repository
tests may create only their ordinary local evidence. Workspace timeout, judge budget,
early stop, and authoritative evaluation remain external.
