# g010-c003: Shadow-price primal–dual loop

This workflow treats optimization attention as a scarce portfolio rather than a
sequence of isolated ideas. A MODEL_0/high read-only dual accountant examines the
whole live state and assigns integer shadow prices totaling 100 to four stable
resource accounts: data movement, math pipeline, launch/control, and occupancy.
A shell-only settler validates the exact bounded schema and applies fixed
three-quarter inertia against the previous epoch. Invalid, missing, duplicated,
out-of-range, or non-summing reports retain the prior vector. Report text is
never executed, scored, or used to choose a graph edge.

MODEL_1/max is the sole primal implementation and release owner. It independently
checks the ledger against the task, code, and ordinary local evidence, then
performs one complete edit/test/commit/submit turn while allocating attention
across the priced accounts. The aim is to prevent repeated whack-a-mole search:
an attractive local mechanism should not consume every deep turn while another
global resource constraint quietly dominates geometric mean.

## Falsifiable token-efficiency hypothesis

The prior record shows that max-effort MODEL_1 convergence can establish useful
frontiers, but single-example diagnostics, candidate transactions, and reactive
gates often spend coordination tokens or chase one regime at a time. A damped
global price vector should give each expensive MODEL_1 turn a stable multi-resource
allocation while spending only one MODEL_0/high advisory turn per epoch and no
tokens on voting, competing candidates, retries, or release review.

The short-horizon prediction is a correctness-passed authoritative
`all_geomean > 4.597943399779631` before `34,562,602` cumulative real agent
tokens, strictly beating generation 9's best child at its token point. The next
prediction is `all_geomean > 7.71163654974875` before `60,825,682` tokens. The
primary prediction is `all_geomean > 17.369495194615535` before `467,345,199`
tokens. Reaching any boundary without its corresponding strict authoritative
improvement falsifies that claim. Only external authoritative ledger rows joined
to real session-token accounting count; price vectors, local tests, commits, and
agent claims do not.

The mechanism is independently falsified if fewer than three of the first four
MODEL_0 visits emit valid four-account vectors, or if the first four MODEL_1 turns do
not explicitly investigate both of the two highest-priced accounts before
choosing a change. These observations are audit evidence only and never control
an edge.

## Exact structural diff from the frozen parent

- Change the entry from `MODEL_0_explorer` to `ledger_open`.
- Remove `MODEL_0_explorer:MODEL_0/max/generic actor` and add
  `MODEL_0_dual_pricer:MODEL_0/high/read-only dual accountant`.
- Remove `MODEL_1_optimizer:MODEL_1/max/generic actor` and add
  `MODEL_1_primal_builder:MODEL_1/max/sole implementation and release owner`.
- Add shell-only `ledger_open`, `price_settle`, and `epoch_close` nodes.
- Remove parent edges `MODEL_0_explorer -> MODEL_1_optimizer` and
  `MODEL_1_optimizer -> MODEL_0_explorer`.
- Add the branch-free ring `ledger_open -> MODEL_0_dual_pricer -> price_settle ->
  MODEL_1_primal_builder -> epoch_close -> ledger_open`.
- Reduce MODEL_0 effort from max to high and prohibit it from editing, committing,
  or submitting; it may run existing local checks read-only. Retain MODEL_1/max
  and give it exclusive live-source and release custody.
- Add one persistent four-integer ledger, exact schema validation, fixed
  three-quarter price inertia, deterministic fallback, two-second healthy
  pacing, and capped `5/10/20`-second failure backoff.

This is not a progress or score gate, fixed curriculum, quota, roadmap, ballot,
frontier ratchet, tabu router, candidate duel, fair queue, reproducibility
handshake, reviewer quorum, verification funnel, snapshot or shadow pipeline,
session braid, semantic relay, escrow, rollback, race, source lease, live weave,
deadline turnstile, source thermostat, write-ahead contract, commit admission,
lineage recombination, representation forge, successor release, counterexample
compiler, or hypothesis stack. Its state is a damped global allocation vector,
not a candidate, patch, example, vote, score, route, or release certificate.

## Execution and safety

`run.sh` resolves the shared cell repository and launches exactly one fresh model
process at a time from that repository. The controller stores only fixed,
overwrite-only artifacts below `.runs/flow`; the ledger is advisory and cannot
modify source. Prompts prohibit network access, downloads, dependency installs,
detached work, and manual edits to task instructions, workflow/workspace state,
benchmarks, judge state, ledgers, datasets, references, baselines, submission
transport, or harnesses. Agents use only existing repository tools. Workspace
timeout, judge budget, authoritative scoring, early stop, and token accounting
remain external.
