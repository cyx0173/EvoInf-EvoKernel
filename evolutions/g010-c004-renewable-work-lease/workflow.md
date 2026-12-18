# g010-c004: Renewable work lease

This workflow gives each frozen max-effort model a renewable lease on the one live
incumbent. MODEL_1 enters first. While an actor is alive, the controller samples a
deterministic fingerprint of regular-file paths and contents under `solution/` every
five seconds. A new fingerprint renews that actor's inactivity deadline for another
300 seconds. Natural process exit or 300 consecutive seconds without a new concrete
solution state closes the turn; the controller reaps the process, retains its live
work, and hands the same incumbent to the other model.

The lease is a boundary mechanism, not a quality proxy. A changed fingerprint does
not mean improvement and never selects a node, effort, rollback, release, or
candidate. Both boundary outcomes have the same fixed successor. Agents are told not
to manufacture meaningless writes; only authoritative judge evidence can establish
quality.

## Falsifiable token-efficiency hypothesis

The frozen parent pays for every max-effort invocation until process exit even after
the actor's last concrete repository advance. A renewable inactivity lease preserves
unusually productive long turns, while ending analysis, retry, or tool-use tails that
have produced no new solution state for five minutes. Retaining max effort for both
models preserves the capability that eventually reached the parent's best, and the
fixed cross-model handoff supplies a fresh context after an objectively inactive
interval.

The short-horizon prediction is a correctness-passed authoritative
`all_geomean > 7.71163654974875` before `60,825,682` cumulative real agent tokens.
The primary prediction is a correctness-passed authoritative
`all_geomean > 17.369495194615535` before `467,345,199` cumulative real agent
tokens. Reaching either token boundary without its corresponding strict score
improvement falsifies that claim. Local tests, fingerprints, commits, receipts, and
agent assertions cannot satisfy it.

## Exact structural diff from the frozen parent

- Replace entry `MODEL_0_explorer` with controller node `MODEL_1_lease_open`.
- Remove generic actor nodes `MODEL_0_explorer(MODEL_0,max)` and
  `MODEL_1_optimizer(MODEL_1,max)`.
- Add `MODEL_1_incumbent_tenant(MODEL_1,max)` and
  `MODEL_0_incumbent_tenant(MODEL_0,max)`, retaining both frozen model mappings and max
  effort but giving each explicit incumbent-tenancy duties.
- Add four controller nodes: `MODEL_1_lease_open`, `MODEL_1_lease_settle`,
  `MODEL_0_lease_open`, and `MODEL_0_lease_settle`.
- Remove the two process-exit-only parent edges. Add the six-edge ring
  `MODEL_1_lease_open -> MODEL_1_incumbent_tenant -> MODEL_1_lease_settle ->
  MODEL_0_lease_open -> MODEL_0_incumbent_tenant -> MODEL_0_lease_settle ->
  MODEL_1_lease_open`.
- Replace unconditional wait-until-exit boundaries with a first-event boundary:
  natural exit or 300 consecutive seconds without a changed solution fingerprint.
  Each changed fingerprint renews rather than consumes the lease.
- Replace fixed five-second inter-turn sleeps with two seconds after natural success
  or expected lease expiry and capped `5/10/20`-second backoff after process failure.
- Add fixed overwrite-only epoch, prompt, output, opening receipt, settlement receipt,
  and transition files below `.runs/flow`, plus one tracked model PID and one tracked
  pause PID with signal cleanup.

This is not a generations 1–8 progress/quality gate, fixed curriculum, score ratchet,
candidate tournament, fair queue, vote, snapshot pipeline, semantic relay, rollback,
race, concurrent weave, token governor, source lease, fixed deadline, source-size
thermostat, or write-intent valve. In particular, it differs from a hard turn quantum:
there is no maximum duration while concrete work continues, and it differs from a
post-exit change gate because the observation cannot choose the next role or effort.
It also does not use generation 9 lineage recombination, representation forging,
successor release, counterexample compilation, or atomic hypothesis stacks.

## Executable transitions

| Current node | Observable completion | Next node |
| --- | --- | --- |
| `MODEL_1_lease_open` | opening artifacts atomically published | `MODEL_1_incumbent_tenant` |
| `MODEL_1_incumbent_tenant` | natural exit or 300 seconds of solution inactivity | `MODEL_1_lease_settle` |
| `MODEL_1_lease_settle` | child reaped, receipt published, pacing complete | `MODEL_0_lease_open` |
| `MODEL_0_lease_open` | opening artifacts atomically published | `MODEL_0_incumbent_tenant` |
| `MODEL_0_incumbent_tenant` | natural exit or 300 seconds of solution inactivity | `MODEL_0_lease_settle` |
| `MODEL_0_lease_settle` | child reaped, receipt published, pacing complete | `MODEL_1_lease_open` |

All six nodes are reachable and have an outgoing edge. Controller nodes are bounded
and never self-loop. Each cycle includes two real model invocations, and at most one
model process exists at a time. The external workspace timeout remains the stopping
condition for the productive ring.

## Safety and audit behavior

The runner resolves the shared cell repository at `./repo` or the launch directory,
uses `.runs/MODEL_1` as `MODEL_1_HOME`, optionally sources
`.runs/MODEL_0/provider.env`, and invokes only the exact allowed MODEL_0 and
MODEL_1 CLI mappings. Agents work, test, commit, and submit only in the shared
repo with existing local tools. Prompts prohibit network access, downloads, detached
work, and edits to task/workflow/workspace controls, benchmarks, judge state,
ledgers, datasets, references, baselines, submission transport, or harnesses. The
shell reads solution content only to compute the lease fingerprint and never edits
the solution, benchmark, judge, or harness.
