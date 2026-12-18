# Subtractive regularization ring

`lite-g008-c002-subtractive-regularization-ring` alternates destructive search
pressure with constructive convergence over one live shared solution:

```text
simplification_census (shell; file/byte/nonblank-line totals)
        |
        v
MODEL_0_subtractor (high; simplify/edit/test; no commit or submit)
        |
        v
ablation_receipt (shell; observational classification only)
        |
        v
MODEL_1_compounder (max; optimize/test; sole commit/submit owner) --+--> repeat
```

MODEL_0 is not a second proposal lane, reviewer, advisor, voter, or source tenant.
It acts directly on the only live incumbent, but its search operator is
deliberately subtractive: delete dead specializations, collapse duplicated
dispatch, and simplify machinery while retaining correctness. MODEL_1 then owns
constructive optimization from that reduced surface. The census records whether
the intended pressure occurred, but it cannot select a role or restore source.
There is no alternate candidate, snapshot, patch, semantic handoff, or model
output parser.

## Falsifiable token-efficiency hypothesis

The frozen parent lets two max-effort generic actors repeatedly add and repair
specializations. The archive suggests that this can find a very high eventual
score, but only after `467345199` real tokens, while many evolved workflows make
early progress and then strand complexity. Recurrent subtraction should lower
the amount of incumbent machinery each fresh actor must understand, remove
obsolete dispatch paths that tax later reasoning, and periodically expose a
cleaner base for MODEL_1/max to compound. Reducing the MODEL_0 role from max to high
also makes each destructive-constructive pair cheaper than the parent's max/max
pair without weakening the sole release owner.

The early claim is a correctness-passed authoritative `all_geomean` strictly
greater than `5.459699230516782` before `33369513` cumulative real agent tokens.
The middle claim is strictly greater than `7.71163654974875` before `60825682`
tokens. The primary claim is strictly greater than the frozen parent's
`17.369495194615535` before `467345199` tokens. Reaching any stated token
boundary without its strict score improvement falsifies that claim. Only the
external authoritative ledger and real MODEL_0/MODEL_1 session accounting can
satisfy a score claim.

The mechanism prediction is that at least three of the first four completed
MODEL_0 turns produce an `ablation=subtractive` receipt: no increase in regular
solution-file count, a strict decrease in total regular-file bytes, and no
increase in total nonblank lines. Failure to do so falsifies the proposed
regularization mechanism even if a later score happens to improve. Receipts,
local tests, commits, and agent claims cannot satisfy the score claims.

This hypothesis responds to the observed evidence rather than routing on it.
Generation 7's live weave reached `5.159073998674957` and then
`5.705814341729096` at `50083901` tokens, while its source-lease replacement
reached `5.196410567838774` and `5.459699230516782` at `33369513` tokens. The
four marginal-token-pressure artifacts remained dominated. None of those
scores, artifacts, token counters, or feedback paths is read by this workflow.

## Exact structural diff from the frozen parent

- Change the entry from `MODEL_0_explorer` to shell-only
  `simplification_census`.
- Remove parent nodes `MODEL_0_explorer` (`MODEL_0`, max, generic actor) and
  `MODEL_1_optimizer` (`MODEL_1`, max, generic actor).
- Add `MODEL_0_subtractor` (`MODEL_0`, high, subtractive live actor with no commit or
  submission authority) and `MODEL_1_compounder` (`MODEL_1`, max, constructive
  convergence actor and sole committer/submitter).
- Add shell-only `simplification_census` and `ablation_receipt`. They launch no
  backend and spend no agent tokens.
- Remove parent edges `MODEL_0_explorer -> MODEL_1_optimizer` and
  `MODEL_1_optimizer -> MODEL_0_explorer`, both conditioned only on process exit.
- Add the four-edge ring `simplification_census -> MODEL_0_subtractor ->
  ablation_receipt -> MODEL_1_compounder -> simplification_census`.
- Reduce recurrent MODEL_0 effort from max to high; retain MODEL_1 at max.
- Add fixed overwritten census, receipt, prompt, output, and transition files;
  one tracked foreground child; signal cleanup; two-second all-success pacing;
  and capped `5/10/20`-second failure backoff.

The semantic mutation is an alternating search operator, not another control
gate. Unlike generations 1–6 it does not route on change, stall, ballots,
schemas, fixed quotas, score or workload feedback, novelty memory, elapsed
service, reproducibility, verification debt, candidate comparison, snapshot
lookahead, shadow completion, semantic relay, resumed context, content
sampling, preflight races, or transaction status. Unlike generation 7 it does
not cohabit antithetic implementations, meter marginal tokens, interrupt an
owner, run concurrent writers, preempt on submission, or lease source paths.
There is one incumbent, every normal outcome follows the same ring, and the
controller never copies, restores, ranks, or selects source.

## Runtime and safety contract

The runner resolves the single shared Git repository and executes every agent
from it. Controller artifacts live only under `.runs/flow`. It reads solution
files solely to compute an observational census and never reads or edits
benchmark records, judge state, ledgers, or evaluation harnesses. Exactly one
model child or bounded pause exists at a time; signals terminate and reap it.

Agents may inspect, edit, test, commit, and submit only through the shared cell
repository as their roles permit. They may use existing local repository tools,
but may not use the network, download or install anything, start detached work,
or edit task/workspace configuration, benchmark code or records, judge state,
ledgers, datasets, references, baselines, submission transport, or harnesses.
Workspace timeout, judge budget, correctness, scoring, and token accounting are
external.
