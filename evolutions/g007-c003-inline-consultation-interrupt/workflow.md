# Inline consultation interrupt

This workflow gives one fresh MODEL_1/max owner an optional, same-turn way to ask
MODEL_0/high for architecture help without surrendering the live repository or
ending its context:

```text
epoch_open
    |
    +---- MODEL_1_live_owner (max, sole writer/submitter) -------+
    |                                                            |
    +---- request_window                                         |
             |                                                   |
             +-- no valid request before owner exit -------------+--> epoch_close
             |
             +-- one valid request --> MODEL_0_inline_consultant (high, read-only)
                                           |
                    owner exits first ------+---------------------> epoch_close
                                           |
                    MODEL_0 exits first --> answer_publish
                                           |
                                    owner_resume_watch
                                           |
                                      owner exits ----------------> epoch_close
                                                                    |
                                                               next epoch
```

The MODEL_1 process stays alive throughout the request, consultation, and answer.
It may create one request only when an architecture-level uncertainty is
blocking a valuable choice; it must continue other useful work and must never
idle waiting for MODEL_0. A request is admitted only when it is a regular file of
1–4096 bytes containing exactly:

```text
KDA_INLINE_REQUEST_BEGIN
epoch=<current nonnegative integer>
question=<one nonempty line>
KDA_INLINE_REQUEST_END
```

Absent, malformed, stale, or late requests launch nothing. After admission the
window is closed for the epoch. MODEL_0 reads the request, task, instructions, and
live repo but is a read-only advisor: it cannot edit, test, commit, or submit.
If MODEL_0 finishes while MODEL_1 is still alive, the controller atomically publishes
the consultant exit status and at most the final 8192 output bytes. The controller
does not parse or score that text. If MODEL_1 exits first—or both exits are first
observed on one polling boundary—the declared MODEL_1-owner priority cancels and
reaps MODEL_0 and publishes no stale answer. Nothing carries into the next epoch.

## Why this is a different control hypothesis

Previous generations changed who ran next using solution fingerprints, model
ballots, fixed curricula, counters, measured results, novelty memory,
authoritative feedback, service time, reproducibility, elapsed time, quorums,
verification completeness, snapshots, asynchronous completion, semantic
handoffs, persistent sessions, candidate escrow, sampled roles, preflight races,
or rollback transactions. This graph does not select a next actor from any of
those signals. MODEL_1 is already running when help is requested, and remains the
only editor and release owner after the answer arrives.

The distinct mechanism is a demand-driven interrupt inside a live owner turn.
It spends cross-model tokens only when the owner identifies a concrete question,
and the answer is useful only if it returns before that same invocation ends.
It is not a predecessor-to-successor relay or delayed mailbox: no agent exits to
hand off context, no answer survives an epoch, and no session is resumed. It is
not a preflight race or validity join: the deep actor starts first, there is only
one possible consultant, and no competing result is selected.

## Falsifiable token-efficiency hypothesis

The frozen max/max alternation reached authoritative
`all_geomean=17.369495194615535` at `467,345,199` real agent tokens. The best
prior child reached `7.71163654974875` at `60,825,682` tokens. The hypothesis is
that preserving uninterrupted MODEL_1/max implementation context while buying at
most one MODEL_0/high answer only on explicit uncertainty will:

- produce a correctness-passed authoritative `all_geomean > 7.71163654974875`
  before `60,825,682` cumulative real agent tokens; and
- produce a correctness-passed authoritative `all_geomean > 17.369495194615535`
  before `467,345,199` cumulative real agent tokens.

Each claim is falsified independently when its token boundary is reached without
the strict authoritative improvement. Request, response, local test, and
transition files are workflow diagnostics only; they cannot satisfy either
claim. The operational mechanism is also falsified if all of the first six
owner epochs request a consultant, because then the proposed selective token
saving did not occur.

## Exact structural diff from the frozen parent

- Change entry from `MODEL_0_explorer` to controller `epoch_open`.
- Remove the recurrent generic `MODEL_0_explorer:MODEL_0/max/actor` and
  `MODEL_1_optimizer:MODEL_1/max/actor` nodes.
- Add `MODEL_1_live_owner:MODEL_1/max/actor`, the sole editor, tester, committer, and
  submitter, plus `MODEL_0_inline_consultant:MODEL_0/high/advisor`, which is read-only
  and can run at most once per owner epoch.
- Add controllers `epoch_open`, `request_window`, `answer_publish`,
  `owner_resume_watch`, and `epoch_close` for bounded request admission,
  same-turn answer publication, child reaping, and pacing.
- Replace both unconditional alternating edges with a simultaneous owner/watch
  opening, a total request/no-request partition, a total consultant-first/
  owner-first partition with declared same-poll owner priority, and one close
  edge back to a fresh epoch.
- Reduce MODEL_0 from mandatory max-effort editing every half-cycle to optional
  high-effort read-only consultation. MODEL_1 remains max effort but does not exit
  or restart to receive an answer.
- Replace fixed parent sleeps with 200 ms bounded event polling, two-second
  successful-epoch pacing, and capped `5/10/20`-second owner-failure backoff.
  Runtime state is fixed and overwritten; process count is capped at two.

## Execution and safety contract

`run.sh` resolves the shared repository as `repo/` below the cell root, with a
guarded direct-repository fallback. `MODEL_1_HOME` is exactly the cell's
`.runs/MODEL_1`; the optional MODEL_0 provider environment is loaded when present.
The request/answer protocol lives below the shared repo's `.runs/` directory so
the MODEL_1 owner never writes outside the shared cell repo.

Only the fixed MODEL_0 CLI and MODEL_1 CLI are invoked, with
allowed efforts. Signal handlers terminate and reap the owner, consultant, and
bounded pause. Prompts prohibit network downloads, installs, detached work, and
edits to task or agent instructions, workflow/workspace files, benchmark or
judge code/state/records, ledgers, datasets, references, baselines, submission
transport, or evaluation harnesses. Workspace timeout, judge budget,
authoritative evaluation, early stopping, and token accounting remain external.
