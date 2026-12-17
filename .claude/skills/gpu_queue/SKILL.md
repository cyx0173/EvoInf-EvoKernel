---
name: gpu_queue
description: Render hiker-gpud logs (optionally combined with one or more run directories) as a GPU queue timeline PDF -- six panels on a shared time axis: GPU grants / new requests and lease timeouts / queue-wait distribution / per-request occupancy distribution / GPU busy % / gpud in-flight requests -- and print a "last N hours vs the N hours before" text summary to stdout. Use when the user asks to "plot the GPU queue / gpu queue chart / see what's running on the GPUs / why is it getting more congested / plot the GPUs periodically".
---

# gpu_queue -- GPU queue timeline

A visualization skill for **human users** (not for the hiker agent). It grew out of two one-off
scripts: a batch report (dozens of runs sharing 8 GPUs) and its single-GPU mode (one run on one
GPU, re-plotted every 2 hours).

## The six panels (shared time axis, UTC, 15-minute bins by default, **binned by grant time**)

| # | Panel | How to read it |
|---|---|---|
| 1 | GPU grants | Blue = via gpud (selftest / submit precheck / gpu-run); green = host-local lease (seed / official eval) |
| 2 | New requests + lease timeouts | Orange bars = requests received by gpud; red crosses = gave up waiting for a GPU (gpud side + the run's broker.log side, see the data rules below) |
| 3 | Queue wait | p10-p90 band + p50 line + max dots; dashed line = the client's 60-minute wait limit |
| 4 | Occupancy per request | Same layout. **The main cause of congestion is usually here**: request count stays flat, occupancy grows, and the drain rate of 8 GPUs collapses |
| 5 | GPU busy % | Total occupancy within a bin / (GPU count x bin width). Sustained >90% = already at the knee; queueing becomes extremely sensitive to job duration |
| 6 | gpud in-flight requests | Requests sent but not yet finished (ran / timed out / rejected), max per bin. Agents issuing concurrent requests, and requests still queued in gpud after the client gave up (orphans), both push this up |

`--mark ISO=label` draws a vertical marker (for manual interventions such as pause / resume /
handoff).

## Data rules (read before changing the script)

- **Only "done" lines in the gpud log carry a GPU id**; request / timeout / reject lines do not.
  So `--gpu N` only filters panels 1/3/4/5 (grant-related); panels 2/6 always cover the
  **whole gpud**. With a single-GPU gpud (`--gpus 0`) the two coincide; when using `--gpu` on a
  multi-GPU gpud, say so in the report.
- **Seed and official evals are not in the gpud log**: the launcher / broker take the flock on
  `/tmp/hiker-gpu-leases` directly on the host. Without `--run`, the longest stretches on the
  GPU simply vanish. The script fills them in from `eval_meta` (`gpu` / `waited_s` /
  `duration_s`) in `tasks/*/evals/*/result.json`. The end time is taken preferably from
  `ts_eval_end` in `ledger/submissions.csv` (matched by the directory name of `detail_csv`), and
  only falls back to result.json's mtime when there is no match (wrong if the file was copied /
  touched). `selftest-*` and `.presnap-*` go through gpud and are already in its log, so they are
  skipped to avoid double counting.
- **The lease-timeout log format changed once; both are recognized**:
  - gpud: the old version logged an `error: TimeoutError(...)` line (the TimeoutError fell
    through to the handler's catch-all and returned rc=125); the new version logs
    `done gpu=- rc=124 (queued Ns) <lease timeout message>` (never got a GPU, no occupancy
    seconds, not counted in panels 1/3/4/5).
  - broker.log: the old version surfaced an official-eval lease timeout as a `broker error`
    line plus a traceback; the new version logs `done status=error ... error=...<lease timeout
    message>...`. An old-format `broker error` may occasionally be some other exception; check
    the traceback that follows it to tell them apart.
- The log patterns are the `RE_*` constants at the top of `gpu_queue.py`.
- **A gpud restart drops every waiting request held in memory**: each "listening on" line in the
  log resets the in-flight count to zero. If the old log was moved aside at restart (e.g.
  `/tmp/hiker-gpud.log.<yymmdd-HHMM>`), point `--log` at the archived copy to plot that period.
- Queue / occupancy quantiles use **nearest rank**, no interpolation.
- All times are UTC; all text inside the figure is English (matplotlib's default font has no
  CJK glyphs).

## Steps

1. Decide which gpud log, which runs and which GPU to plot. The daemon writes `daemon.log` beside its socket,
   normally `/tmp/hiker-gpu/daemon.log`. The script defaults to `/tmp/hiker-gpud.log`,
   which the background launch example captures. Use `--log` to select the file for your run.
   Check the startup arguments with `ps -eo args | grep '[h]iker-gpud'`.
   The "GPU range" line at the top of the log determines the GPU count in panel 5.
2. Run the script (from the repo root):
   ```bash
   # One run, one GPU (start defaults to the run's launcher.log; PDF goes into the run dir)
   python .claude/skills/gpu_queue/gpu_queue.py --log /tmp/hiker-gpu/daemon.log --gpu 0 \
       --run runs/<run-id>

   # A batch of runs sharing one multi-GPU gpud, with markers for manual interventions
   python .claude/skills/gpu_queue/gpu_queue.py --log /tmp/hiker-gpud.log.<yymmdd-HHMM> \
       $(for r in runs/<batch-prefix>*; do echo --run $r; done) \
       --start 2026-10-22T13:00Z --end 2026-10-26T08:30Z \
       --mark '2026-10-23T02:32:56Z=paused 8 runs' --title 'my batch' \
       --out-dir runs/<report-dir>
   ```
   File name: `gpu_queue[_gpu<N>]_<yymmdd-HHMM>.pdf` (UTC generation time); re-running never
   overwrites older plots. `--bin-min` changes the bin width (30 works for long spans);
   `--summary-hours` changes the summary window length (default 2h).
3. Open the PDF and check: the x axis spans `--start/--end`, marker labels don't overlap, and
   panel 1 has green (given `--run` but no green = the run had no official evals, or `--gpu`
   picked the wrong GPU).
4. Report: the PDF path + the two summary lines from stdout (last window vs the one before:
   grants / new requests / lease timeouts / wait p50, p90, max / mean and max occupancy per
   request / busy % / peak in-flight), and then point out the **cause** visible in the plot, not
   just the symptom. Known patterns:
   - **A single job hits its time limit**: panel 4 shows a 30-45 minute dot, followed by several
     long waits in panel 3, after which short requests get a GPU and finish in 0 seconds (the
     client had already given up) -- gpud does not notice client disconnects.
   - **A single agent issuing concurrent requests**: panel 6 jumps to 7-12, panel 5 >85%, while
     per-request occupancy is not long.
   - **Chronic saturation** (many runs sharing): panel 5 is ~90% from the start, panel 4 grows
     gradually -> panel 3 grows gradually -> as it approaches 60 minutes red crosses appear in
     bulk and panel 6 rises linearly. The request count (panel 2) often actually goes down.

## Periodic plotting

When the user wants "a plot every N hours", create an in-session scheduled task with
CronCreate. Put the full command from step 2 (including `--out-dir`) and the reporting
requirements from step 4 into its prompt, and have it "CronDelete itself after the launcher
exits and the final plot is drawn". Session-level tasks disappear when Claude exits and expire
automatically after 7 days; tell the user this.

## Tests

`tests/test_gpu_queue_skill.py` (hermetic: only tmp dirs and synthetic logs, never touches gpud
or GPUs). This module is not in the `hiker` package and is not in the denominator of the repo's
coverage gate; measure it separately:
```bash
python -m pytest tests/test_gpu_queue_skill.py --cov=.claude/skills/gpu_queue --cov-report=term-missing
```
`ruff check .` does not check it (the `skills` exclude in pyproject matches `.claude/skills/` by
path component). To check it, pass the path explicitly and without `--force-exclude`:
`ruff check .claude/skills/gpu_queue/`.
