# Content-addressed role sampler

This workflow replaces the frozen parent's unconditional max/max alternation with a zero-agent-token deterministic sampler that favors a MODEL_1/max convergence owner and sparsely injects a MODEL_0/high live-repository discontinuity actor. It is intentionally stateless about optimization quality: no score, benchmark row, judge artifact, agent output, elapsed duration, vote, file-change predicate, or validity schema controls an edge.

## Executable graph

`dispatch_sampler` is the entry and the only controller node. At each visit it computes:

1. `repo_state_digest`: SHA-256 over the current Git HEAD and sorted `(relative path, byte count, SHA-256)` records for ordinary non-cache files under `solution/`.
2. `selector_digest`: SHA-256 over the current persistent dispatch index and `repo_state_digest`.
3. `selector_hex_digit`: the first hexadecimal digit of `selector_digest`.

The branch is closed and deterministic:

- If the previous completed actor was not MODEL_0 and the digit is `c`, `d`, `e`, or `f`, dispatch `MODEL_0_discontinuity`.
- Otherwise dispatch `MODEL_1_convergence`. In particular, every MODEL_0 completion forces MODEL_1 next, so MODEL_0 can never run twice consecutively.

The controller atomically records the index, state digest, selector digest, branch reason, and selected node before launching it. The chosen actor runs once in the shared cell repository. Any process exit status follows that actor's sole outgoing edge back to `dispatch_sampler` after a bounded pause. There is exactly one foreground child, no retry self-loop, no background worker, and no growing queue.

## Node contracts

`MODEL_1_convergence` maps exactly to `MODEL_1` at max effort. It is the integration, commit, and submission owner. Each fresh invocation reconciles the live tree, preserves or restores the strongest correct implementation, chooses one high-value bottleneck, implements and tests a concrete optimization, and submits only when ordinary repository-local evidence justifies scarce judge use.

`MODEL_0_discontinuity` maps exactly to MODEL_0 at high effort. It is a sparse counterfactual actor, not an advisor or voter. It challenges one limiting assumption with a bounded alternative, edits and tests directly in the same live repository, and leaves the best correct state for MODEL_1. It may not commit or submit.

Both actors must obey `TASK.md` and repository instructions. They may use only existing repository-provided test, profiling, commit, and submission mechanisms. They must not download from the network, install packages, start detached processes, or edit task/agent instructions, workflow or workspace configuration, benchmark or judge code/state, generated benchmark records, ledgers, datasets, references, baselines, submission transport, or evaluation harnesses. Workspace timeout, judge budget, authoritative scoring, token accounting, and early stopping stay external.

## Why this differs from prior generations

The sampler does not ask a model to choose a route and does not classify progress, validity, novelty, workload balance, reproducibility, verification completeness, or completion. It has no fixed role quota or periodic curriculum: the next eligible diversity turn is remixed by the current solution contents and monotone dispatch index. It also has no persistent session, semantic relay, snapshot, lookahead, asynchronous shadow, fork/join, checkpoint competition, cumulative-service clock, or model-text mailbox. Its graph is a controller-centered conditional star with two return edges, rather than the parent's unconditional two-node cycle or any prior staged pipeline.

## Falsifiable token-efficiency hypothesis

The frozen parent spends one MODEL_0/max call for every MODEL_1/max call. Here a MODEL_0 call is eligible in only four of sixteen selector buckets, runs at high rather than max effort, and is always followed by MODEL_1; the controller itself consumes no agent tokens. The hypothesis is that concentrating fresh turns on MODEL_1 convergence while using content-remixed, nonconsecutive MODEL_0 discontinuities will:

- achieve an authoritative correctness-passed `all_geomean` strictly above `7.71163654974875` before `60,825,682` cumulative real agent tokens; and
- achieve an authoritative correctness-passed `all_geomean` strictly above the frozen parent's `17.369495194615535` before `467,345,199` cumulative real agent tokens.

Each claim is independently falsified when its stated token boundary is reached without the strict authoritative improvement. Selector receipts and local results are control/audit evidence only and cannot satisfy either claim.

## Exact structural diff from the frozen parent

- Entry changes from `MODEL_0_explorer` to controller node `dispatch_sampler`.
- Removes `MODEL_0_explorer:MODEL_0/max/generic_actor` and `MODEL_1_optimizer:MODEL_1/max/generic_actor`.
- Adds `dispatch_sampler:controller/content_addressed_selector`, `MODEL_1_convergence:MODEL_1/max/actor`, and `MODEL_0_discontinuity:MODEL_0/high/actor`.
- Removes unconditional edges `MODEL_0_explorer -> MODEL_1_optimizer` and `MODEL_1_optimizer -> MODEL_0_explorer`.
- Adds the complementary sampled edges `dispatch_sampler -> MODEL_0_discontinuity` for eligible `c-f` buckets and `dispatch_sampler -> MODEL_1_convergence` otherwise.
- Adds unconditional-on-exit return edges from both actors to `dispatch_sampler`.
- Reduces MODEL_0 effort from max to high, makes MODEL_1 the sole commit/submit owner, eliminates consecutive MODEL_0 calls, and adds an auditable monotone index plus fixed-size overwritten dispatch/transition records.
- Replaces the parent's fixed five-second alternation with two-second success pacing and capped `5/10/20`-second failure backoff, serialized child tracking, and signal cleanup.
