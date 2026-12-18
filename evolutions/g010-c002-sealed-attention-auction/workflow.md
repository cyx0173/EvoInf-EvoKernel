# Sealed attention auction

This candidate replaces the frozen parent's unconditional pair of expensive generic
turns with a market for the next max-effort turn. Every epoch has three agent calls:
MODEL_0/low prices one experiment, MODEL_1/low independently prices one experiment, and
only the bidder with the greater shell-computed utility receives a fresh max-effort
actor turn. All agents see the same live shared repository; only the winning actor
may edit, test, commit, or submit.

The bid format is fixed and bounded:

```text
KDA_ATTENTION_BID_V1
bidder=MODEL_0|MODEL_1
proposal_id=<8 to 16 lowercase hexadecimal characters>
expected_gain=<integer 1..5>
agent_cost=<integer 1..5>
regression_risk=<integer 1..5>
experiment=<one nonempty printable line>
KDA_ATTENTION_BID_END
```

The controller accepts exactly one eight-line block of at most 4096 bytes. It
computes `utility = 6*expected_gain - 2*agent_cost - regression_risk`. Higher
utility wins. A valid exact tie goes to MODEL_0 on odd epochs and MODEL_1 on even epochs;
an invalid bid loses to a valid bid, and two invalid bids fall back to MODEL_1. These
conditions are closed, observable, and deterministic. The prose experiment does
not affect clearing. The winning bid is untrusted orientation, so its max-effort
owner must verify the proposal against TASK.md, source, and ordinary local evidence
before acting.

## Falsifiable token-efficiency hypothesis

The frozen parent pays for both MODEL_0/max and MODEL_1/max on every cycle, independent
of whether either model has the stronger next experiment. This flow pays two low
prices and exactly one max implementation turn. The hypothesis is that current-state
pricing will concentrate max reasoning on higher-value work and therefore obtain a
correctness-passed authoritative `all_geomean` strictly above
`4.597943399779631` before `34562602` cumulative real agent tokens, strictly above
`7.71163654974875` before `60825682` tokens, and strictly above the frozen parent's
`17.369495194615535` before `467345199` tokens.

Each prediction is falsified if its token boundary is reached without the stated
strict authoritative improvement. The allocation mechanism is independently
falsified if fewer than three of the first four completed auctions contain two
valid bids, or if the winning actor ignores its selected experiment without first
disproving it. Bid utilities, local tests, commits, and model claims cannot satisfy
the score predictions; only external authoritative ledger evidence joined to real
session-token snapshots can.

## Exact structural diff from the frozen parent

- Change the entry from `MODEL_0_explorer` to the controller `epoch_open`.
- Remove `MODEL_0_explorer` (`MODEL_0/max`, generic actor) and `MODEL_1_optimizer`
  (`MODEL_1/max`, generic actor).
- Add `MODEL_0_bidder` (`MODEL_0/low`, read-only advisor), `MODEL_1_bidder`
  (`MODEL_1/low`, independent read-only advisor), `MODEL_0_winner` (`MODEL_0/max`, actor),
  and `MODEL_1_winner` (`MODEL_1/max`, actor).
- Add controller nodes `epoch_open`, `auction_clear`, and `epoch_close`; controllers
  run fixed shell logic and are not agents or models.
- Remove the unconditional edges `MODEL_0_explorer -> MODEL_1_optimizer` and
  `MODEL_1_optimizer -> MODEL_0_explorer`.
- Add the bid chain `epoch_open -> MODEL_0_bidder -> MODEL_1_bidder -> auction_clear`,
  the closed utility branch from `auction_clear` to exactly one max actor, both
  actor exits to `epoch_close`, and `epoch_close -> epoch_open` after bounded pacing.
- Replace two max calls per parent cycle with two low read-only calls plus one
  utility-selected max call. Unlike the generation 4 quorum, no bidder approves an
  existing candidate; unlike the generation 2 join, bids are never fused; unlike
  the generation 6 race, both fixed bids settle before clearing and neither process
  is cancelled. The controller never reads benchmark, judge, ledger, submission,
  source-size, elapsed-time, token, Git-lineage, or candidate-quality evidence.

## Runtime and safety contract

`run.sh` resolves the shared Git repo at `./repo` or the launch directory, initializes
`.runs/MODEL_1` as `MODEL_1_HOME`, optionally sources `.runs/MODEL_0/provider.env`, and
serializes exactly one tracked child. Bids, prompts, outputs, epoch state, and the
latest receipt are fixed overwrite-only files below `.runs/flow`; no per-epoch file
growth occurs. HUP, INT, TERM, and EXIT clean up the foreground agent or tracked
pause. Healthy epochs pause two seconds; failed calls use capped 5/10/20-second
backoff.

The controller does not read or edit benchmark, judge, ledger, harness, dataset,
reference, task, workspace, or submission-control state. Advisors are read-only.
The selected actor may intentionally edit the solution and use only existing local
repository test and submission mechanisms. Network downloads, package installation,
detached work, and evaluation-system edits are forbidden. Workspace timeout, judge
budget, authoritative scoring, token accounting, and early stopping remain external.
