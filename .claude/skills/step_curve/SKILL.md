---
name: step_curve
description: Draw a step-curve PDF for every kernel task of a hiker run (x = official score speedup / sol_score, y = investment; one staircase with three vertical rulers - wall time / cumulative output tokens / cumulative cost $ - plus a per-agent cost pie). Scores come from each task ledger's official evals, tokens/cost from the agent session logs, and model prices are cached in api_price.json in this directory. Use when the user says "draw the step curve / visualize a run".
---

# step_curve - staircase plot of a run's results

A visualization skill for **human users** looking at experiment results (not for the
hiker agent). Given a run directory, it generates `tasks/<op>/vis/step_curve.pdf` for
every kernel task: a 1x3 three-panel figure.

**Panels 1 and 2 - "what did this score level cost".** The x axis is the official score,
on a different scale in each panel (the same data with another ruler shows how much
pricier each gain gets once the baseline is matched):

- Panel 1 x axis: `speedup_vs_sol_geomean` (<= 1; 1.0 = reached SOL)
- Panel 2 x axis: `score_mean`, i.e. **sol_score** (0.5 = matches baseline, 1.0 = SOL)

The y axis is **investment**, but **each panel has only one step curve**; the three y
axes are **three rulers** for it:

1. The left axis, **wall time (minutes)**, is the curve's real coordinate (each point
   uses the official eval's `ts_eval_end` - the moment the better score was confirmed)
2. The first right axis, **cumulative output tokens (k)**, and the second, **cumulative
   cost $**, **draw no line**: they only place ticks at each step's height, labelled
   with the value at that moment (taken at `ts_submit` - what had been spent when the
   submission was made)

All three grow monotonically with time, so they are the same curve read differently.
An earlier version drew three lines with unrelated units that could overlap entirely
(in one task the token line and the cost line lay on top of each other), which was pure
redundancy. A faint **reading rail** runs across at each step's height to the rightmost
ruler; without it the offset rulers cannot be matched up by eye. Spine/ticks/label share
a color = axis identity; the curve itself is neutral ink.

**Steps point up-left (`where="pre"`; do not change it to `post`).** The meaning is "the
score stays flat while investment keeps rising (vertical segment), until a submission
pushes the score up (horizontal segment)" - e.g. the speedup stays at 0.2x while wall
time < 10 min and jumps to 0.8x after 10 min. Drawing with `post` reads as "score first,
spend later", the opposite of what happened. The **faded tail** at the end (score flat,
investment still rising) = spend after the last score gain without any further gain.

**Panel 3** is the task's **cost share per agent (driver/model)** as a pie; each wedge is
labelled `agent / absolute cost $ / percent`, and the title gives the task's total cost,
so no legend is needed.

**Legend: marker shape = which agent set the step** (colors are taken by the three y
axes, so the shape legend is drawn in ink). Legend text is always the **real
driver/model** (e.g. `claude/deepseek-flash`, `codex/deepseek-v4-pro`), **never** the role name
from run.yaml (`large_model` / `small_model`) - role names are config placeholders and
tell the reader nothing. The mapping is built by `build_display()` from run.yaml's
`agents[].driver/model` (driver defaults to `agent_defaults.driver`).

**Step rules**: the seed row is the curve origin **unconditionally** (anchored even if
the seed is partial_fail, otherwise the curve has no origin); after that only rows with
`eval_status==ok` **and** an improved best-so-far raise a step. The seed is drawn as a
**hollow green circle** (`SEED_COLOR`; hollow = not a step set by any agent) and labelled
**torch reference** in the legend (the seed is the starting kernel derived from the
task's reference.py - correct but slow - so the curve origin = where the unoptimized
torch reference sits relative to SOL).

## Data sources (in order of authority; not interchangeable)

- **Scores: `tasks/<op>/ledger/submissions.csv`** (the official eval ledger; the broker
  is its only writer). **Never use selftest.csv** - selftests are not authoritative. By
  default only rows with `eval_status == ok` (all workloads passed) enter the staircase;
  a partial_fail geomean covers passing shapes only and is not comparable across rows.
  If a task never has an ok row, it falls back to all rows and annotates the figure.
- **Token details: the run's `.agent-home/` session files** (round logs carry no usage).
  Each run has one agent container whose `/root/.claude/projects` and `/root/.codex` are
  mounted at `runs/<id>/.agent-home/{claude/projects, codex}`; **they survive the
  container, so read them directly, no docker cp needed** (the script's `--sessions`
  defaults to `<run_dir>/.agent-home`; old docker cp directories `claude-projects/` and
  `codex-sessions/` are still accepted):
  ```
  runs/<id>/.agent-home/claude/projects/  # claude CLI session jsonl
  runs/<id>/.agent-home/codex/            # codex CLI rollout jsonl
  ```
  claude: `message.usage` + `timestamp` + `cwd` on `type=assistant` lines (deduplicated
  by message.id; streamed chunks of one message repeat the usage).
  **Model name normalization**: the `message.model` a relay returns to claude may carry a
  prefix (e.g. `relaypool/deepseek-flash`); `norm_model()` takes the last segment before
  the price lookup - without it everything is "missing model price".
  codex: `turn_context` gives cwd/model; use the **`last_token_usage`** of
  `event_msg/token_count` (incremental - do not also add the total; input already
  includes cached, so subtract cached when recording `in`).
  Events are assigned to tasks by `in_workspace()`: a cwd of `<task>/submit` **or any
  subdirectory** counts (agents `cd` into subdirectories they create; one run spent 92
  turns / $68.55 inside `submit/dev`, and exact matching once silently under-counted
  that by 27%).
  **Run directories renamed afterwards (slug added) still match**: the session cwd
  records the old name, and `runs/<old>` and `runs/<old>-<slug>` are treated as the same
  run (missing this once turned a whole batch of renamed runs into "no session data").

## Agent attribution (marker shapes and pie colors depend on it)

Each step's marker shape and each pie wedge's color need to know "which agent was this".
Two sources:

1. **Preferred: the `agent` column of `submissions.csv`**. It is written by
   `hiker submit` inside the agent process, from the `HIKER_AGENT` environment variable
   (injected by the driver in `run()` from the agent name). New runs always have it.
2. **Fallback: round intervals from `logs/flow.log`**. Old runs (from before HIKER_AGENT
   was injected) have an empty `agent` column; the script parses `round N agent=X` /
   `round N done` into `[(start,end,agent)]` and looks up which interval `ts_submit` falls into.

The pie assigns session events to agents through run.yaml's `model -> agent` mapping
(sessions only carry the model name), falling back to the flow.log intervals.

## Time-window filtering (keep it)

If the run directory ran a failed attempt (see `aborted-run-*/`), the old session files
have the **same `cwd`** as the current task; without filtering their tokens/cost get
counted (300+ events from other models once leaked in). The script filters session events
to this attempt's window `[t0-60s, t_hi+60s]`, where `t0` = earliest `ts_submit` and
`t_hi` = the later of the latest `ts_eval_end` and the end of the last round in flow.log.
Before switching runs, confirm this window still covers only the current attempt.

## Price protocol (api_price.json)

`api_price.json` in this directory caches model prices (USD per million tokens),
**layered by provider (the host of the API base_url)** - the same model may cost
differently on different relays, so they must not be mixed:

```json
{"api.deepseek.com": {
   "_base_url": "https://api.deepseek.com/anthropic",
   "deepseek-flash": {"input_per_mtok": 0.3, "output_per_mtok": 1.2,
                      "cached_input_per_mtok": 0.006, "cache_write_per_mtok": 0.3}}}
```

`provider_key()` takes the host from `base_url` in `run.yaml` or `agent_defaults.base_url`.
For DeepSeek, Claude Code uses `/anthropic` and Codex uses the root URL. Both use
`api.deepseek.com` prices. The table uses peak rates for DeepSeek and the five-minute
cache write rate for Kimi, consistent with the [benchmark](../../../docs/benchmarks.md#model-prices).

When something is missing (**a new model, or a new base_url / relay**): **WebSearch
first** (official price list / the relay's price list); if not found or uncertain -
relay prices usually cannot be found - **ask the user with AskUserQuestion**, then write
the answer into **that host's section** of api_price.json (cached, so it is not asked
again). A different API url is a different provider: look up / ask again, never reuse
another host's prices. Never make up prices. Defaults for optional fields: cached = input
price, cache_write = input price. Keys starting with `_` (such as `_base_url` /
`_source` / `_readme`) are metadata and are ignored by the script.

### Relay aliases (`_aliases`) - without them a model's cost is **silently** counted as 0

`message.model` in session files is **the name the relay returns to the CLI**, which is
not necessarily the name declared in run.yaml. Observed in practice: on one relay, every
session of a declared model reported an internal code name (consistently across seven
runs, while other models on the same host reported their real names). The mismatch is
**not an error but a distortion**: events find no price, so the whole cost ruler is
marked "no data" and that agent vanishes from the pie, while the token ruler still has
numbers, so the figure looks like "this model cost nothing" (one task was under-counted
by half this way: $12.44 -> $22.86 after the fix).

The mapping goes into that host's `_aliases` (alias -> name declared in run.yaml):

```json
"relay.example.com": {"_aliases": {"<name-reported-by-relay>": "deepseek-flash"}}
```

The script prints two warnings; **read stderr for both**: one is for models declared in
run.yaml without a price; the other is for **models that actually appear in the sessions
without a price** (`⚠️ models seen in the sessions but not in run.yaml / the price
table`) - only the latter catches alias mismatches, so when it appears add `_aliases`
instead of dismissing it as noise.

## Steps

1. Confirm the run directory. Session logs are in `runs/<id>/.agent-home/` (mounted by
   the per-run container and kept after it is removed; if the directory is missing, the
   run never ran a real agent or uses the old layout).
2. Check that each agent's (model, base_url) pair in run.yaml is in the matching host
   section of api_price.json; fill in missing ones per the protocol above (on start the
   script prints missing `model@provider` pairs to stderr).
3. Run the plotting script (matplotlib, PDF output; the style follows the dataviz rules:
   validated categorical colors, thin lines, >= 8pt markers, legend always present. The
   one exception is that **the labels and ticks of the three y axes use the series
   colors** - with several axes on one plot, color is the only link between an axis and
   its ticks, and without it you cannot tell which ruler is which; all other text stays
   ink):
   ```bash
   python .claude/skills/step_curve/step_curve.py <run_dir> \
       --prices .claude/skills/step_curve/api_price.json
   # only old runs (session directories from docker cp) need --sessions <tmp>
   ```
4. Open / screenshot each PDF and check: **do step corners point up-left** (vertical then
   horizontal; down-right means `where` is reversed), does the x axis only increase, do
   the ticks on the two right rulers line up with the step heights (the reading rails
   run to the rightmost one), do labels overlap (especially the offset rulers and the pie
   labels), does the marker legend show real driver/model, **is every agent declared in
   run.yaml present in the pie** (if one is missing, check `_aliases`), are $ and % all
   labelled, and is the total cost plausible. Report each task's PDF path, final
   speedup / sol_score and total cost to the user. No need to dig the total cost out of
   the PDF (its text is glyph-encoded); stdout prints one line per task:
   `[step_curve] <task> total cost $X | <agent> $Y ...`.

> Text in the figures is **always English**: the default matplotlib font on the host and
> in the container has no CJK glyphs, so CJK text renders as a row of empty boxes.

## Known limits

- Token attribution matches the session cwd (submit and its subdirectories); agent work
  outside the task directory (e.g. probes) is not counted.
- Cost includes cache_read / cache_write at their prices (default = input price); codex
  reasoning tokens are already included in output_tokens and are not double-counted.
- When a run is re-run for several attempts, session files accumulate, and the curve is
  a merged view of all attempts.
