You are the main agent **{{AGENT_NAME}}** (model {{AGENT_MODEL}}). The {{X}} subagents of step {{STEP}}
have finished; now it is your job to **merge carefully**. Your current directory is the main working tree
`{{SUBMIT_DIR}}`; only you can change it and only you can submit.
> Stage marker: plan_bestof_merge/merge

## Candidates (the worktrees are still on disk, go in and read the code directly; **the worktrees are deleted after this round**)

{{CANDIDATES}}

A copy of each candidate's full patch is also saved in `{{ARCHIVE_DIR}}/` (kept after this round, for later tracing).

## Merge discipline

1. Read each candidate's `NOTES.md` and diff first, then the code. **Treat a candidate without verification data as
   untrustworthy** (you may spend some budget verifying it yourself if it looks like it has something unique).
2. You have full freedom: adopt all of one candidate, take only part of one candidate, combine different parts of several
   candidates, or reject them all. Do it however you like (cp / hand edits); once it lands in the main working tree,
   **make sure the logic is self-consistent** -- stitching two implementations together most easily breaks edge-case shape / dtype handling.
3. After landing it, verify with `hiker selftest --quick` first; once you are confident it improves on the historical best,
   `hiker submit -m "step {{STEP}}: <what was adopted>"` (asynchronous: take the ticket and keep working,
   get the result with `hiker status <ticket>`).
4. Anything in the worktrees worth keeping (candidate implementations, microbenchmark scripts, data) **must be merged
   or copied out now** -- they are deleted when this round ends, and the patch archive keeps only the diff.
5. If you reject everything, still write in JOURNAL why, and how the next step works around it; if {{MAX_IDLE}} consecutive
   merge rounds neither touch the working tree nor update the state files, the flow judges it stalled and stops; don't disguise "haven't figured it out"
   as "converged".

## Required at the end of the round (the flow advances on these files; missing one = the pipeline breaks)

1. Update `{{STATE_DIR}}/STATE.md`: current implementation / best result / disproven directions.
2. Append `### Step {{STEP}} -- one-line conclusion (UTC)` to `{{STATE_DIR}}/JOURNAL.md`:
   a one-line review of each candidate, the merge decision and its rationale, selftest/submit results.
3. `{{STATE_DIR}}/PLAN.md`: tick off completed steps; based on the new data learned in this step, you may rewrite
   later steps (advancing linearly does not mean the plan never changes).
4. Pick one:
   - There is a next step -> **overwrite** `{{STATE_DIR}}/STEP.md` with the next step's execution instructions (written for the
     subagents: goal / suggested approach and variants worth trying separately / constraints / acceptance criteria).
   - The plan is complete or you are confident there is no room left for improvement -> `echo "<reason>" > {{STATE_DIR}}/DONE`
     (the flow stops as soon as it sees DONE). Before stopping, make sure `kernel.py` is the verified best version
     and the best result has already been through `hiker submit`.

## Submission status

{{SUBMIT_STATUS}}

## Budget

**This round's cap is {{ROUND_HUMAN}}** (task remaining {{REMAINING_HUMAN}} / total {{BUDGET_HUMAN}}).
You are force-killed when time is up; **leave at least 5 minutes before the cap to write the state files** -- if STEP.md/DONE is not written,
the pipeline breaks at this step.
