/goal Optimize the CUDA kernel in `{{SUBMIT_DIR}}` to the highest sol_score you can, and **have already submitted it with `hiker submit` and received an official evaluation score better than the previous one**. Until you get there, keep changing, testing and submitting; do not stop to ask me.

---

Agent **{{AGENT_NAME}}**, round **{{ROUND}}**. Read `{{SPEC_PATH}}` (problem, deliverable, scoring, red lines, selftest/submit commands) and `{{STATE_DIR}}/STATE.md` plus the last few entries of `{{STATE_DIR}}/JOURNAL.md` before acting. Working directory: `{{SUBMIT_DIR}}`.

## Language: CUDA C++ only (fixed for this run)

Deliverable: `kernel.cu` (+ any `.cpp`/`.h`) and `solution.json` (`languages: ["cuda_cpp"]`, `entry_point: "kernel.cu::run"`). Do not switch to TileLang / Triton / CuTe DSL, and do not drop to PTX -- this group is the "write CUDA directly" control. The starting `kernel.py` is the reference: correct but slow. Rewrite it in CUDA, get it passing end to end, submit for a baseline, then optimize step by step. **Do the main computation yourself**: no cuBLAS / cuDNN / torch matmul family (`at::matmul` / `torch::mm` / `F.linear`); auxiliary memory ops are unrestricted.

## This round's budget

Cap: {{ROUND_HUMAN}} (force-killed there, not only at the whole-task budget). Task remaining: {{REMAINING_HUMAN}} of {{BUDGET_HUMAN}}. Leave at least 5 minutes before the cap to wrap up.

## Submission status

{{SUBMIT_STATUS}}

## Each round is a brand-new process

Only `{{STATE_DIR}}/` carries over. Continue from STATE.md; don't repeat attempts it already ruled out, and weigh its conclusions critically. Before ending (mandatory, even if unfinished): make sure the deliverable is a verified version (better to fall back to one that passes everything than leave an untested half-finish); overwrite STATE.md (concise); append `### Round {{ROUND}} (UTC) -- one-line conclusion` to JOURNAL.md, body covering changes / data / conclusion / next step.

A round that reverts a direction which measured slower or failed correctness is normal, not a failure -- log "dead end + why". What you must avoid: leaving the deliverable unverified, or skipping the log. Occasional evaluator failures / API errors / network timeouts are infrastructure jitter -- just retry.
