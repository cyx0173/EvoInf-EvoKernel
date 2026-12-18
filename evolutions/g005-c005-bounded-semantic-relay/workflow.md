# Bounded semantic-relay workflow

This candidate makes fresh MODEL_0 and MODEL_1 sessions communicate through a
strict, size-capped edge payload instead of relying only on whatever state can
be rediscovered from source and scattered local output.

```text
                         valid MODEL_0 packet
  MODEL_0_experiment (high) -----------------> MODEL_1_integrator (max)
          |                                            |
          | failed / invalid packet                    | any exit
          v                                            |
  MODEL_1_context_recovery (low, read-only) -----------+
                                                       |
                         next valid packet or fallback |
          +--------------------------------------------+
          v
  MODEL_0_experiment (high)
```

Every actor is asked to finish with exactly one packet:

```text
KDA_HANDOFF_BEGIN
state=<nonempty single line>
hypothesis=<nonempty single line>
changes=<nonempty single line>
evidence=<nonempty single line>
next=<nonempty single line>
KDA_HANDOFF_END
```

The shell accepts a packet only when both markers occur exactly once, the block
has exactly seven lines in that order, every value is nonempty, and the block is
at most 6144 bytes. Packet text is explicitly untrusted: receiving actors must
confirm it against source and evidence. A zero-exit MODEL_0 turn with a valid
packet goes straight to MODEL_1/max. The exact complement goes once to a
MODEL_1/low read-only recovery node, which sees only the current repo and an
8192-byte tail of MODEL_0 output. Recovery always proceeds to integration; invalid
recovery output becomes a deterministic shell-written fallback rather than a
retry loop. MODEL_1 integration always returns to MODEL_0 with either its valid
packet or the same kind of fallback.

This control variable is communication completeness, not candidate quality.
The runner never reads or compares benchmark scores, judge results, ledgers,
solution fingerprints, commits, elapsed service, or historical candidates to
choose an edge. The packet does not authorize submission and cannot establish
correctness.

## Falsifiable token-efficiency hypothesis

Fresh CLI sessions currently spend material reasoning tokens reconstructing
the predecessor's active hypothesis, exact changes, failed approaches, and
measurement interpretation from repository state. A validated handoff of at
most 6144 bytes should reduce that rediscovery while preserving MODEL_0's
architecture search and MODEL_1's max-effort convergence. The recovery node is
paid for only when that bounded channel is unavailable.

The early prediction is a correctness-passed authoritative
`all_geomean > 6.166100336690081` before `18278796` cumulative real agent
tokens, strictly improving generation 4's best authoritative score/token point.
The primary prediction is a correctness-passed authoritative
`all_geomean > 17.369495194615535` before `467345199` cumulative real agent
tokens. Reaching either token boundary without its strict score improvement
falsifies the corresponding claim. Only external authoritative ledger evidence
and real MODEL_0/MODEL_1 session accounting can satisfy or falsify these claims.

## Exact structural diff from the frozen parent

- Replace entry node `MODEL_0_explorer` (`MODEL_0/max`, generic actor) with
  `MODEL_0_experiment` (`MODEL_0/high`, packet-guided bounded experiment actor).
- Replace `MODEL_1_optimizer` (`MODEL_1/max`, generic actor) with
  `MODEL_1_integrator` (`MODEL_1/max`, packet-guided deep integration actor).
- Add `MODEL_1_context_recovery` (`MODEL_1/low`, read-only missing-context advisor).
- Remove unconditional edges `MODEL_0_explorer -> MODEL_1_optimizer` and
  `MODEL_1_optimizer -> MODEL_0_explorer`.
- Add `MODEL_0_experiment -> MODEL_1_integrator` for zero exit plus one valid bounded
  packet, and `MODEL_0_experiment -> MODEL_1_context_recovery` for its deterministic
  complement.
- Add unconditional completion edge
  `MODEL_1_context_recovery -> MODEL_1_integrator` and return edge
  `MODEL_1_integrator -> MODEL_0_experiment`.
- Add a validated 6144-byte semantic payload to actor handoffs, an 8192-byte
  recovery-input cap, fixed overwritten controller files, deterministic
  fallback packets, serialized child tracking, and capped `2/5/10/20`-second
  status-aware pacing.
- Reduce recurrent MODEL_0 effort from `max` to `high`; retain the convergence
  actor at MODEL_1/max and spend MODEL_1/low only on a broken communication edge.

Unlike generation 1, the branch does not gate effort on solution changes,
stalls, or an agent's EXPLORE/REFINE opinion. Unlike generation 2, there is no
workload curriculum, phase count, quota, cadence, roadmap, or competing-plan
validity join. Unlike generation 3, it has no score ratchet, evidence router,
tabu list, sole-owner continuation, authoritative imbalance feedback, or
checkpoint duel. Unlike generation 4, it has no service-time scheduler,
reproducibility certificate, elapsed-engagement allocation, concrete-candidate
quorum, or verification-debt classifier. Its falsifiable mechanism is bounded
semantic continuity across otherwise fresh sessions.

## Execution and safety contract

`run.sh` resolves the shared repo as `repo/` beneath the cell root, with a
validated direct-repository fallback, and runs every agent with that repo as
its working directory. The only controller writes are fixed files under the
cell's `.runs/flow`; agent edits, tests, commits, and submissions must use the
shared repo and existing repository mechanisms. The recovery advisor is told
not to modify files, test, commit, or submit.

Only one foreground process or bounded pause exists at a time. HUP, INT, and
TERM terminate the tracked child. Prompts forbid downloads, installs, detached
processes, and edits to tasks, agent instructions, workflow/workspace settings,
benchmark or judge code/state/records, ledgers, datasets, references, baselines,
submission transport, and evaluation harnesses. Workspace timeout, judge
budget, token accounting, and authoritative scoring remain external.
