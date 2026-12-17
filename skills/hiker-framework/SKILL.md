---
name: hiker-framework
description: The environment you run in, explained from inside your container - the round loop that starts and kills you, what persists between rounds, which paths are writable, how GPUs are borrowed, the two images, how selftest / submit / official scoring work, how correctness is judged, and what each hiker exit code means. Load it at the start of every GPU-kernel task, before your first `hiker` command, and whenever a hiker command exits non-zero.
---

# The hiker framework, seen from your container

You are a coding agent optimizing one GPU kernel task. You are not alone with a GPU: you
sit inside a framework that schedules you, borrows GPUs on your behalf, grades your work
and decides what counts. Knowing its shape saves you from the most common ways of wasting
a round.

```
 your container (one per run)                    the host
 ┌───────────────────────────────┐               ┌─────────────────────────────────────┐
 │ you (claude / codex / agy CLI)│               │ flow: starts / kills you each round │
 │   no GPU, no docker           │  gpu.sock     │ hiker-gpud: GPU queue               │
 │   hiker selftest / gpu-run ───┼──────────────►│   └─ short-lived exec container,    │
 │                               │               │      exactly 1 GPU, no network      │
 │   hiker submit ──► outbox/ ───┼──────────────►│ broker: git snapshot -> official    │
 │                               │               │   eval -> ledger -> gate (verdict)  │
 └───────────────────────────────┘               └─────────────────────────────────────┘
```

Read `task/SPEC.md` for the interface, scoring metric, quota and local hardware.
Follow the round prompt for your role, deadline and any required language, target or
handoff format. The examples below describe the default workflow.

## 1. Rounds: you are one turn of a longer loop

- A *flow* starts you with a prompt, once per round. The prompt states **this round's time
  limit** ("at the deadline the process is killed") and the whole task's remaining budget.
- At the round deadline your process is killed. Everything in your context is lost. The next
  round - you again, or another agent/model - starts from files only:
  - `submit/` (your git repo: the code and its history),
  - `state/STATE.md` (current best, what works, what was ruled out, next step) and
    `state/JOURNAL.md` (one entry per round).
  **Update STATE.md before you run out of time**, not at the very end.
- Your round also ends when you exit. A successful round with no changes under `submit/` counts as
  *idle*; several idle rounds in a row can end the whole task as "converged" (depends on the
  flow). Don't stop early while there is still something worth trying.
- Some flows put several agents on the same task: in turn (relay) or **at the same time in the
  same workspace**. They share one submission quota. Always `git log --oneline` and re-read a
  file before editing it; never assume it still holds what you remember.

## 2. Filesystem map

Paths are identical inside and outside the container, so absolute paths in SPEC.md work as-is.

| Path | Access | What it is |
|---|---|---|
| `<task>/task/SPEC.md` | read-only | your brief - read it first |
| `<task>/task/manifest.json` | read-only | machine-readable task metadata (quota, metric, problem dir) |
| `<task>/task/problem/` | read-only | custom ops only: definition.json, reference.py, workload.jsonl, maybe timings.csv / eval.py |
| `<task>/submit/` | **read-write** | git repo with your deliverable (`kernel.py` + `solution.json` by default) |
| `<task>/state/` | **read-write** | `STATE.md`, `JOURNAL.md` - memory across rounds |
| `<task>/evals/` | **read-write** | one directory per evaluation (`detail.csv`, logs, traces) |
| `<task>/ledger/` | read-only | `submissions.csv` (official, authoritative) and `selftest.csv` |
| `<task>/queue/` | read-only | the submission queue (host-managed) |
| `<task>/outbox/` | (hiker only) | requests to the host; `hiker` writes it, don't touch it |
| `<task>/logs/` | read | round logs and the prompts you were given |
| `$HIKER_ROOT` (the hiker repo) | read-only | framework code; `runs/` shows only your run, `ops/` is masked |
| `$HIKER_BENCH_REPO` (also `/sol-execbench`) | read-only | SOL-ExecBench: `examples/<language>/`, `docs/solution.md` |
| `/tmp` | read-write | scratch, **invisible** to the host and to GPU containers |

Read-only paths really are read-only (`Read-only file system`); the ledger and queue are
written by the host on your behalf. Your container has network access (e.g. for `pip
install --target` into the workspace); the GPU containers do not.

## 3. Compute: every GPU operation goes through the host

Your container has **no GPU device**. `python my_kernel.py` with CUDA cannot work here.

- **`hiker gpu-run -o $PWD/out.txt <cmd...>`** - development / profiling. Borrows one GPU, runs
  `<cmd>` in a short-lived container and returns its exit code.
  - Image: the *agent* image (same as your workspace: CuTe DSL 4.6.3 + IKET, Triton,
    TileLang). Runs as root with `SYS_ADMIN`, so `ncu` can read hardware counters.
  - Sees only **your task directory** (read-write) and the benchmark (read-only); no network.
    Files it creates are given back to your user afterwards.
  - Exactly one GPU is visible, always as index 0.
  - **Always pass `-o` with an absolute path**; without it the output is not collected.
    **Never write `--` before the command** (it becomes the command: rc 127,
    `--: command not found`). A `--` belonging to the command itself is fine
    (`hiker gpu-run -o $PWD/t.txt run-iket ... -- python k.py`).
  - Don't hand-roll `sol-execbench ...` through gpu-run to "evaluate": it is detected, moved to
    the eval image, and its numbers go nowhere. Use `hiker selftest`.
- **`hiker selftest`** - evaluation, see section 5.
- GPUs are shared with other agents and experiments and handed out from a queue. A wait of
  minutes is normal under load, not a hang. Keep each GPU job short and targeted.

Profiling hygiene: profiler outputs are large (an IKET raw trace can reach many GB).
Write them under your task directory, keep conclusions in STATE.md, and **delete the raw
output** (including the `iket/` subtree of a `run-iket` output dir) once read. Ask IKET
for `--postprocess perfetto` and one representative workload, not `all`.

## 4. Two images, two CuTe DSL versions

| | agent image | eval image |
|---|---|---|
| used by | your workspace, `hiker gpu-run` | `hiker selftest`, `hiker submit` (pre-check), official eval |
| CuTe DSL | 4.6.3 + IKET (`run-iket`) | **4.4.2** (the official evaluation stack) |
| also | Triton (patched), TileLang 0.1.11, ncu | same Triton / TileLang |

CuTe DSL code that imports and runs under `gpu-run` (4.6.3) may use APIs missing from
4.4.2. Use selftest to check compatibility. Only host-scored submissions count toward acceptance.

## 5. Evaluating your work: selftest vs submit

| | `hiker selftest` | `hiker submit -m "what changed and why"` |
|---|---|---|
| authority | none - a hill-climbing signal | **the only score that counts** |
| cost | unlimited | **limited quota** + minimum interval (see `hiker status`) |
| blocking | yes | waits for a snapshot pre-check (quick by default, `--precheck full` for all) and host confirmation, then returns a ticket |
| workloads | `--quick` first 25% (default), `--random P`, `--full` | always all |

The loop:

```
read SPEC -> change code -> hiker selftest --quick -> not passing / not faster? change again
                                  | passes and is clearly faster
                           hiker submit -m "..."   (returns a ticket; don't wait)
                                  | keep working
                           hiker status <ticket>   (later)
```

- **Never submit untested code.** One failing workload scores 0 and drags the mean down far
  more than being slow. `hiker submit` refuses snapshots that fail its quick pre-check
  (rc 6, quota not charged), but that is a safety net, not your test.
- Quick selftests skip reference timing and use fewer iterations: compare quick against quick
  only. If `--quick` keeps improving and `--random 0.25` does not, you are tuning for the
  first few shapes.
- Spend the quota like save points: submit the first version that passes everything (even
  if slow), then only clear, explainable improvements. Make sure the last good version is
  submitted before the budget ends - unsubmitted work does not exist.
- Re-submitting an unchanged commit wastes quota and only re-rolls measurement noise.
- While a ticket is queued, keep working (read docs, draft the next version in a separate
  file, profile). Use `--wait` only when you truly have nothing else to do.

## 6. What gets evaluated: a git snapshot

`hiker submit` runs `git commit` on the whole workspace and the host evaluates
**`git archive` of that commit**. So:

- Uncommitted or ignored files are not evaluated; everything committed is.
- Move half-finished experiments out of the tree or delete them before submitting; they may
  break the evaluation.
- `submit/.gitignore` (written by hiker) keeps profiler outputs (`iket_out*/`, `*.pftrace`,
  `*.trace.json`, `*.ncu-rep`, `*.nsys-rep`, `__pycache__/`) out of snapshots. Keep it; add your
  own rules if needed; never `git add -f` such files.
- To keep a checkpoint without spending quota, just `git commit` yourself.
- Your `-m` message goes into the ledger: it is what later rounds see about this attempt.
- The outer loop may move the workspace to a previous best commit. Start every round with
  `git log --oneline` and `git status`.

## 7. Scoring

SPEC.md's "Scoring" section says which metric this task uses:

- **sol_score** (SOL-ExecBench tasks; custom ops with speed-of-light times):
  `(baseline - sol) / ((yours - sol) + (baseline - sol))` per workload: 0.5 = on par with the
  baseline, 1.0 = speed of light, failure = 0. Task score = mean over all workloads.
- **speedup** (custom ops without SOL times): `baseline / yours` per workload, 1.0 = on par,
  failure = 0. Task score = mean.

The baseline is fixed for this task. SOL-ExecBench uses a recorded timing. A custom
operator may use a measured implementation or its own reference. Check `solution.json`
and git history before assuming that the current workspace still contains the seed.
`speedup_vs_sol_geomean` close to 0 means there is still a lot
of room; close to 1 means you are near the hardware limit.

## 8. How correctness is judged (stock evaluator)

Per workload, the evaluator generates inputs and compares your outputs with the reference,
**10 times with fresh random inputs**; every round must pass before timing starts:

- output count, **shape and dtype must match exactly** (returning fp32 for a bf16 output fails);
- element-wise `|out - ref| <= max_atol + max_rtol * |ref|`, and at least
  `required_matched_ratio` (default 0.99) of the elements must satisfy it; `max_error_cap`,
  if set, bounds the largest absolute error;
- any NaN / Inf fails (matching `-inf` only allowed when the workload says so); an all-zero
  output where the reference is non-zero fails;
- reward-hack detection: patching timing or correctness functions, injecting threads or
  streams, lazy outputs -> `REWARD_HACK`. Optimize the kernel, not the measurement.

Timing uses CUPTI GPU kernel time (launch overhead excluded), median over iterations,
L2 flushed between runs. Tolerances are per workload in `workload.jsonl`.
A custom op may ship its own `eval.py` (in `task/problem/`); then read it - its rules apply.

## 9. Reading results

```
state=DONE  ACCEPTED (new best)  eval_status=ok  score_mean=0.7696
  passed=16/16  speedup_vs_baseline=...  speedup_vs_sol_geomean=0.311
```

- `passed` not full? Fix that before anything else: open the `detail` CSV and find the
  non-`PASSED` rows (`INCORRECT_NUMERICAL`, `INCORRECT_SHAPE`, `RUNTIME_ERROR`, ...). It is
  often one shape out of range or a precision issue.
- `KEPT (did not beat the best so far)` - not a disaster, but ask why a change you expected
  to help made it slower; that is usually more informative than the score.
- History: `hiker status`; raw data: `ledger/submissions.csv` and `ledger/selftest.csv`. The
  same commit measured twice can differ by several percent: treat small differences as noise.

## 10. Exit codes

| Command | rc | Meaning / what to do |
|---|---|---|
| `selftest` | 0 / 3 | evaluation ok / not ok (read the detail CSV) |
| `submit` | 0 | ticket queued, or completed with `--wait` |
| | 4 | quota exhausted, or minimum interval not reached - wait, don't retry in a loop |
| | 5 | `git commit` failed - fix the repo state |
| | 6 | pre-check selftest failed - not queued, quota not charged; fix and resubmit |
| | 7 | host did not answer in time; "withdrawn" = not queued, not charged |
| `status <ticket>` | 0 / 1 / 2 | done / no such ticket / still queued or running |
| `gpu-run` | (cmd's rc) | your command's own exit code |
| | 124 | command timed out on the GPU, or no GPU lease within the wait limit (see message) |
| | 125 | GPU daemon error |
| | 126 | out of bounds: `-o` path, cwd or a mount outside your task directory |
| | 127 | docker could not start the job - or you wrote `--` before the command |
| any | 1 | no `task/manifest.json` found from the cwd upwards: `cd` into the task or pass `--task-dir` |

## 11. Optional skills

Use these when installed. If unavailable, continue with the local examples and tools.

- **KernelWiki** - Hopper/Blackwell kernel techniques and real-world PR index. Query it before
  rewriting (`python3 scripts/query.py ...` in the skill directory).
- **ncu-report-skill** - Nsight Compute methodology; collect with `hiker gpu-run -o $PWD/out.txt ncu ...`.
- **iket-profiling-skill** - in-kernel timelines for CuTe DSL kernels (`run-iket`, agent image).
