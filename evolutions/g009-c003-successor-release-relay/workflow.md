# g009-c003: Successor-release relay

## Falsifiable token-efficiency hypothesis

The frozen parent lets an actor postpone submission until the tail of the same long optimization turn. Generation 8 replacement r001 demonstrates the resulting failure mode: a locally correct 1.3873x artifact existed but never reached an authoritative submission before timeout. This workflow moves release responsibility across the edge. Each successor must validate and, when justified and not already submitted, submit the exact inherited live state before beginning its own new edit. The successor then performs one focused optimization turn whose result is released at the beginning of the following visit.

Front-loading inherited-state release should turn completed useful work into authoritative evidence without buying a separate reviewer or release agent. Reducing MODEL_0 from max to high should also retain architectural diversity at lower token cost while MODEL_1/max remains the deep convergence engine.

The short-horizon claim is that the flow obtains a correctness-passed authoritative `all_geomean` strictly above 4.663971685760057 before 51,929,810 cumulative real MODEL_0/MODEL_1 tokens and strictly above 7.71163654974875 before 60,825,682 tokens. The parent-level claim is that it obtains a correctness-passed authoritative `all_geomean` strictly above 17.369495194615535 before 467,345,199 tokens. Each claim is falsified when its token boundary is reached without the corresponding strict score improvement. The release mechanism is independently falsified if the first four completed successor visits inherit at least one locally correctness-supported, previously unsubmitted candidate but yield no correctness-passed authoritative submission. Local measurements, process exits, commits, and agent statements cannot satisfy any authoritative score claim.

## Exact structural diff from the frozen parent

- Entry changes from `MODEL_0_explorer` to `MODEL_1_inherited_release_optimizer` so a max-effort convergence actor establishes the first handoff.
- Remove `MODEL_0_explorer` (`MODEL_0/max`, generic exploration) and `MODEL_1_optimizer` (`MODEL_1/max`, generic continuation).
- Add `MODEL_1_inherited_release_optimizer` (`MODEL_1/max`, actor): release-check the inherited state before edits, then perform one focused convergence turn.
- Add `MODEL_0_inherited_release_explorer` (`MODEL_0/high`, actor): release-check the inherited state before edits, then perform one focused discontinuity turn.
- Replace `MODEL_0_explorer -> MODEL_1_optimizer -> MODEL_0_explorer` with `MODEL_1_inherited_release_optimizer -> MODEL_0_inherited_release_explorer -> MODEL_1_inherited_release_optimizer`.
- Both edges remain total process-exit edges with bounded status-aware pacing. MODEL_0 effort changes from max to high; MODEL_1 remains max.
- Release ownership changes from self-selected, potentially end-of-turn submission to successor-owned, beginning-of-turn release of the inherited state. Both actors may submit only through the repository-provided mechanism.

This is not a source-surface thermostat, subtractive/rebuild ring, deadline turnstile, write-ahead intent transaction, or coherence admission valve. It also has no progress/stall gate, fixed curriculum or quota, typed-plan join, frontier/benchmark router, candidate tournament, service queue, snapshot/rollback, semantic relay, persistent session, race, concurrency, path lease, token governor, consultation interrupt, or submission-triggered preemption. The graph has no conditional branch at all; the mutation is the cross-edge timing and ownership of release work.

## Runtime and safety contract

`run.sh` resolves the shared cell repository, reads `TASK.md`, and invokes exactly one fresh child at a time. Agent prompts forbid network use, detached work, and edits to task, benchmark, judge, ledger, dataset, reference, workspace, submission-transport, or harness artifacts. Agents may edit, test, commit, and submit only in the shared cell repository and only through repository-provided commands.

The runner uses the exact allowed MODEL_0 and MODEL_1 command mappings, `.runs/MODEL_1` as `MODEL_1_HOME`, and optional `.runs/MODEL_0/provider.env`. It tracks and cleans up the active agent or pacing process on signals. A successful turn receives a two-second pacing delay; consecutive failures receive capped 5/10/20-second backoff. Output, prompt, and transition receipts below `.runs/flow` are overwritten rather than accumulated. The shell does not inspect benchmark or judge evidence, assess candidate quality, alter source, submit, or enforce external timeout and judge budgets.
