# The flow abstraction

A **flow** is the Python class that schedules agent rounds for one EvoKernel task.
It chooses which agent works next, what the agent sees and when to stop.
See the [design document](../DESIGN.md#52-flow-contract) for the contract and
[exit codes](return_code.md) for how the SDK classifies each round.

## 0. What a flow controls

The flow decides whether agents work in sequence or concurrently, how they
hand off work and which results influence scheduling. The SDK handles driver
calls, timeouts, failure classification, backoff, effort changes, budget
accounting, logging and idle detection. The launcher writes `flow_result.json`.

Start with the [single-agent loop](../flows/ralph_loop_variants/basic/flow.py)
or try the [complete example](#5-writing-a-new-flow).

## 1. Two inheritance chains plus one handle

```
Flow(abc)                          TaskHandle               Driver(abc)
  +- run(task)  <- only abstract     +- round(agent, ...) ------+- build(prompt, cwd) <- only abstract
                                     +- render(tpl, **kw)        +- ClaudeDriver
  +- RalphLoop                       +- ensure_state/read_state  +- CodexDriver
  |                                  |                           +- AgyDriver
  +- FlameChase                      +- log / finish(reason)     +- ScriptDriver
  +- LiveWeave                       +- flow_result(name)
  +- FixAcrossWorkloads
  +- PredictThenCalibrate      Agent = driver + name + stats/backoff state
  +- PlanBestofMerge, *Critic, GoalCuda, ralph_loop_variants/...
```

### 1.1 `Flow` (`src/hiker/flow/base.py`)

```python
class Flow(abc.ABC):
    name = "flow"
    def __init__(self, cfg, flow_dir)          # cfg = the whole `flow:` section of run.yaml
    @abc.abstractmethod
    def run(self, task: TaskHandle) -> None    # the only thing a subclass must implement

    DEFAULT_ROUND_FRACTION = 0.5
    def round_timeout(self, task) -> float
    @property min_round_secs                   # cfg.min_round_secs, default 300
    @property max_idle                         # cfg.max_idle, default 3
```

- `cfg` is the raw dict of the `flow:` section of `run.yaml`; subclasses read
  their own parameters with e.g. `self.cfg.get("max_turns", 48)`. **There is no
  schema and no validation**: a new parameter works as soon as it is added, at
  the price that a misspelled one is silently ignored.
- `flow_dir` points at `flows/<name>/` (`<name>` may include a group
  directory, see section 1.2, rule 2); `task.render()` reads templates from its
  `prompts/` subdirectory.
- The `name` class attribute **plays no part in dispatch** (dispatch is by
  directory path); it is self-description for logs.

### 1.2 Dispatch: dynamic import plus a subclass scan, not a registry

`load_flow()` in `src/hiker/orchestrator/launcher.py`:

```python
def load_flow(flow_name, cfg) -> Flow:
    flow_dir = pathlib.Path(cfg.get("dir") or (util.repo_root() / "flows" / flow_name))
    path = flow_dir / "flow.py"
    spec = importlib.util.spec_from_file_location(
        "hiker_flow_" + re.sub(r"\W", "_", flow_name), path)
    ...
    classes = [v for v in vars(mod).values()
               if isinstance(v, type) and issubclass(v, Flow) and v is not Flow]
    if not classes: raise TypeError(...)
    return classes[0](cfg, flow_dir)     # <- takes the first one
```

Three hard constraints; violating them does not produce a helpful error:

1. **A `flow.py` may contain only one `Flow` subclass.** With two, the first in
   `vars()` order (the one defined first) is silently used and the other never
   runs. To share logic, factor out functions or mixins, not a second `Flow`
   subclass.
2. **The flow name is the path, relative to `flows/`, of a directory that
   contains `flow.py`**, and `flow.name` in `run.yaml` must match it - unless
   `flow.dir` is set, in which case location is entirely up to `dir` and
   `name` is used only for logs and the run-directory-name check (section 4).
   Paths may be nested: `flows/ralph_loop_variants/cute-only/` is named
   `ralph_loop_variants/cute-only`. A group directory without `flow.py` is not
   a flow and `hiker new` does not accept it. In run directory names `/` is
   written as `-` (`util.run_id_flow()`); in the module name every `/ - .`
   becomes `_` - a module name containing `.` would be treated by importlib as
   a package path.
3. `flow.py` is loaded with `exec_module`, so **import-time side effects run
   again for every task and every attempt** (the launcher calls `load_flow`
   for every `run_task`). Do no heavy work at module top level.

By contrast, the driver chain uses a **dictionary registry** `DRIVERS`
(`flow/drivers/__init__.py`), and `make(spec)` looks up the `driver:` field.
The two mechanisms differ on purpose: flows are pluggable external
directories, drivers are a closed set inside the repo.

### 1.3 `TaskHandle` (`base.py`): the flow's entire world

Not part of the inheritance hierarchy; it is the **capability handle** passed
to `run()`. Its docstring states the boundary:

> It does not know that sol-execbench exists, nor how scores are computed.

A flow can use scores to schedule rounds. `submit_status_text()` reads recent
official results for prompt interpolation, and staged lowering flows read the
ledger to detect a plateau. Keep score calculation in the benchmark adapter
and acceptance in the host gate. The launcher consumes the structured result
returned by the SDK and writes `flow_result.json`.

Capabilities:

| Method | Purpose | Notes |
|---|---|---|
| `round(agent, prompt, *, timeout, label)` | **Run one round**, returns a `RoundResult` | The only place in the repo that calls an agent CLI |
| `render(tpl, **vars)` | Render `<flow_dir>/prompts/<tpl>` with `{{KEY}}` placeholders | Built-ins: `TASK_ID / TASK_DIR / SPEC_PATH / SUBMIT_DIR / STATE_DIR / BUDGET_HUMAN / REMAINING_HUMAN / SUBMIT_STATUS` |
| `ensure_state / read_state / state_file` | Cross-round memory under `state/` | **No size limit** (sizes are measured and logged) |
| `log(msg)` | Write `logs/flow.log` + stdout | Locked, safe under concurrency |
| `finish(reason)` | Record the exit reason | Defaults to `budget_exhausted` if never called |
| `budget` | `total / elapsed / remaining / exhausted` | Every loop condition should use it |
| `idle_streak` | Consecutive rounds with no change | Maintained by `round()` |
| `spec_text` / `submit_status_text()` | Task statement / quota and score history text | The latter is for prompt interpolation |

Templates can use `{{SUBMIT_STATUS}}` directly: it reads the ledger live and
inserts "n/N submissions used, current best score, last three entries".
**Round prompts are re-read every round**, so editing `prompts/*.md` affects an
active experiment. Edit a run-specific copy to keep other runs reproducible.

### 1.4 `Agent` (`base.py`) and `Driver` (`flow/drivers/__init__.py`)

Each `Agent` represents one configured member of the flow. Its name, driver,
round counts, failure streak and configured effort persist across rounds.
The SDK updates these values when a round finishes. A new CLI session can
therefore start with the same agent's current effort and failure history.

`Driver` uses the template-method pattern with a single abstract method:

```python
@abc.abstractmethod
def build(self, prompt, cwd) -> (argv, env_overrides)   # subclasses only build the command line
def run(...) -> DriverRun                                # fixed in the base class: containerize / await sentinel / reap
```

`build_agents()` puts `name` into the driver's options; the driver injects it
into the container environment as `HIKER_AGENT`. The `agent` column of
`ledger/submissions.csv` relies on it - that is how multi-agent comparisons
tell who submitted what.

## 2. Six things the shared layer handles for you

Call `TaskHandle.round()` to run a round. The SDK and the selected driver handle
the following steps.

1. **Launch and completion.** For a containerized CLI, the driver launches
   `docker exec -d`. Its exit status reports whether the launch succeeded.
   To detect completion, the driver waits for the whole line
   `### hiker round end rc=$N nonce=<per-round random string>` with the current
   nonce. This prevents an old log echoed by the agent from ending the round.

   The driver saves the prompt as `logs/round-NNN-<agent>.prompt.md`.
   Claude Code and Codex read plain text from stdin. Antigravity (`agy`) reads
   a user message encoded as NDJSON from the matching `.stdin.jsonl` file via
   `--input-format stream-json`. All three keep the prompt off the command line.
   The host-side `script` driver exposes `logs/last_prompt.txt` through
   `HIKER_PROMPT_FILE`.
2. **Reaping on timeout.** When `_await` hits the deadline, `_kill` sends
   TERM then KILL to the process tree inside the container and **confirms it
   is dead** (it writes a `.killed` marker file and reads it back). If it
   cannot confirm, it appends a warning line to the round log.
3. **Failure classification.** `budget.classify()` -> `ok / idle / apifail /
   timeout`; claude's NDJSON (keyed `type`), agy's NDJSON (keyed `event`) and
   codex's plain text take three different paths -- a new NDJSON CLI without its
   own branch falls into the plain-text heuristic, which only fires under 2000
   bytes, so its failed rounds would all be scored ok/idle. See
   [`return_code.md`](return_code.md).
4. **Backoff and effort degradation.** On `apifail`, back off
   `30 * 2^(streak-1)` seconds (capped at 600 s); from `fail_streak >= 2`, step
   down one effort level along `max -> high -> medium -> low`. As soon as a
   round is OK or IDLE (`fail_streak` back to 0) the effort returns to the
   configured `Agent.base_effort` and `flow.log` records the restore. Without
   the restore, one short gateway outage would leave the rest of a task
   running at low effort, silently changing experimental conditions.
5. **Idle detection.** `vcs.tree_fingerprint(submit_dir)` is taken before and
   after each round. It hashes **file contents**, not
   `git status --porcelain` (which prints the same thing when two consecutive
   rounds modify an already-dirty file, and would misreport idleness). It also
   deliberately does not touch the index, so it never competes with
   concurrent commits for `.git/index.lock`.
6. **Budget and logs.** `timeout` is automatically capped at
   `budget.remaining` (the last round may not overrun the budget); every round
   writes `logs/round-NNN-<agent>.log`; at the end `flow_result()` aggregates
   round counts, per-kind counters, `per_agent`, `exit_reason` and `head`.

### 2.1 Round length: always use `self.round_timeout(task)`

```python
def round_timeout(self, task) -> float:
    cap = self.cfg.get("max_round_secs")
    cap = float(cap) if cap is not None else task.budget.total * self.DEFAULT_ROUND_FRACTION
    return min(cap, task.budget.remaining)
```

**The default is half the total budget.** When the round cap is decoupled
from the total budget, a long-budget run is chopped into dozens of rounds,
each ending with a forced KILL that throws away the agent's context; the next
round has to climb back from STATE.md. In one observed run (a 24 h budget with
a 1800 s cap) every round ended `kind=timeout rc=124`; one round submitted in
its 7th minute and the remaining 22 minutes of analysis were lost.

Two serial rounds that both hit the default cap can consume the entire
budget. Early exits leave time for more rounds. Use `max_round_secs` to
reserve turns for a relay. Call `self.round_timeout(task)` for the shared
limit. Staged flows may shorten it further at a stage deadline.

**The agent must see this number too.** Every prompt template of every flow
has a `{{ROUND_HUMAN}}` placeholder, rendered by `flow.py` with
`ROUND_HUMAN=util.human_secs(self.round_timeout(task))`. The rendered value
and the `timeout` argument **must come from the same `round_timeout()` call**
(store it in `rt` and use it twice); otherwise `budget.remaining` changes
between the two calls and the deadline the agent sees drifts from the real kill
time. Showing only the remaining total budget is the original bug: with a 24 h
budget and a 1800 s round cap, the agent believed it had a whole day and was
killed after 30 minutes. Copy the pattern from an existing flow.

## 3. How flows use the SDK

A flow chooses participants, prompts, persistence, concurrency and stop
conditions. See the [flow catalog and defaults](run_config.md#choose-a-flow)
for a user-facing comparison. For an implementation example, start with
[the basic serial loop](../flows/ralph_loop_variants/basic/flow.py).

The single-language groups and the multi-level lowering `-prompt` groups under
`flows/ralph_loop_variants/` are not new shapes: their `flow.py` is identical
to `ralph_loop_variants/basic` as it was when they were frozen; only `round.md` differs (see
section 4.4).

The `-script` groups (`ralph_loop_staged`) are `ralph_loop_variants/basic` plus a layer of
**time-enforced stage scheduling**: the stage table splits the total budget
into three parts by `flow.stage_gates` (default: the remaining budget falling
to 2/3 and 1/3 of the total); each round's cap is
`min(self.round_timeout(task), time to this stage's deadline)`, so a round
never crosses a stage boundary; stage information is passed through
`task.render(..., STAGE_BLOCK=...)`; after each round, submissions in the
ledger are reconciled against `[stage=...]` by submission time. It uses only
`TaskHandle.render` / `round` / `budget`, `ledger.submissions` / `best_row`,
`task.idle_streak` and `agent.fail_streak`, plus one generic launcher hook:
**fields a flow puts into `task.flow_extra` (a dict) are merged into
`flow_result.json`** (`orchestrator/launcher.py`, next to
`_solo_tail_seconds`); it uses this to record its stage history. Copy it when
writing a similar "the flow manages stages, the prompt only receives the
conclusion" shape. It also carries switches for "fork the run at the moment of
a stage change" (`checkpoint_on_advance` / `lock_stage` / `round_offset` /
`budget_total_secs`): checkpoints are written synchronously inside the flow
process, between rounds (`snapshot_task()`), and the fork itself is done by
the out-of-flow tool `tools/stage_fork.py`. The flow only "leaves forkable
state behind as-is" and "runs in the locked stage"; it never starts a run
itself.

Three reusable patterns:

**(a) Role -> agent mapping by name, with a fallback** (shared by `fix_across_workloads`
and `predict_then_calibrate`):

```python
def _agent_by_role(self, task, role_key):
    by_name = {a.name: a for a in task.agents}
    if role_key in by_name:
        return by_name[role_key]
    # fallback: large_model = the last one (usually stronger), small_model = the first
    return task.agents[-1] if role_key == "large_model" else task.agents[0]
```

So these two flows **expect two agents named `large_model` and `small_model`
in `run.yaml`**; a name mismatch raises no error and silently uses the
fallback.

**(b) Convergence must span a full scheduling unit**, not a single round:
`flame_chase_variants/basic` uses `max(max_idle, len(agents))`, `fix_across_workloads` uses
`max(max_idle, ring_len)`. Otherwise one agent's single idle round would be
mistaken for overall convergence.

**(c) Some relays wait until every participant hits the failure threshold.**

```python
if all(a.fail_streak >= int(self.cfg.get("max_infra_streak", 5)) for a in task.agents):
    return task.finish("infra_failure")
```

In `plan_bestof_merge` the main agent can trigger an early stop on its own.
In `live_weave` each thread checks its own `fail_streak` and
exits early, so the second half may naturally degrade to a single agent - this
is allowed and recorded as `solo_tail_seconds`.

### 3.1 Concurrent edits in `live_weave`

Each configured agent has a worker thread. In the two-agent case both run
**at the same time** in **the same workspace**, reading and
writing the same `kernel.py` and communicating through code comments. **There
is no file-level locking** - overwriting each other and reading half-written
files are part of the experiment itself. The only exceptions are two physical
constraints, handled by **backoff and retry rather than mutual exclusion** so
the agents still never coordinate:

- `git commit` hitting `.git/index.lock` **fails hard** (a crash, not
  contamination) -> `vcs.git()` retries with backoff, 6 attempts;
- quota increments / ledger appends -> the lock is on the **ledger/queue**,
  not on the workspace (`_submit_lock()` in `cli/main.py`).

Start/stop: both start together; the first to finish **does not trigger
wrap-up**; wrap-up happens when the later one also finishes. The early one is
not restarted - its exit is its conclusion.

`TaskHandle` owns a `threading.Lock`; all writes to `rounds` and agent counters
inside `round()` happen under it, so **calling `task.round()` concurrently is
safe**. What is not safe is bare variables the flow accumulates itself in
`run()`.

## 4. Changing prompts for a single experiment: `flow.dir`

The in-repo `flows/<name>/prompts/*.md` belong to the **class** (wording shared
by this scheduling shape). Instructions specific to one experiment (no Triton,
mandatory IKET profiling, per-run strategy constraints) belong to the
**instance**. There is no "instance parameter" channel: `render()`'s
variables are the eight built-in keys plus the kwargs the flow passes, and
`run.yaml` cannot inject anything. So the only way is for the run to **carry
its own copy of the flow**.

```bash
cp -r flows/flame_chase_variants/basic runs/<run-id>/flow
$EDITOR runs/<run-id>/flow/prompts/round.md
```

```yaml
flow:
  name: flame_chase_variants/basic
  dir: flow          # relative paths are anchored to the run directory; absolute paths are accepted
```

**One switch controls both**, with no second path:

```python
# launcher.load_flow
flow_dir = pathlib.Path(cfg.get("dir") or (util.repo_root() / "flows" / flow_name))
path     = flow_dir / "flow.py"               # <- exec_module
return classes[0](cfg, flow_dir)              # <- stored as Flow.flow_dir
# launcher -> TaskHandle(flow_dir=flow.flow_dir)
# TaskHandle.render -> self.flow_dir / "prompts" / template
```

`flow.name` then has only two roles: logging (including the `flow` field of
`meta.json` / `flow_result.json`) and the run-directory-name check
(`yymmdd-hhmmss-{name}[-{slug}]`, with `/` in `name` written as `-`;
non-conforming names only produce a warning). **It no longer participates in
locating the flow**; keep the original name.

### 4.1 Path normalization (`plan.normalize_flow_dir`)

`flow.dir` is resolved to an absolute path inside `plan.load()`; **relative
paths are anchored to the run directory, not the current working directory.**

This step is necessary. Without it, `flow.dir` would be the raw YAML string
until `load_flow` wraps it in `pathlib.Path()`, and since nothing in the repo
calls `os.chdir`, a relative path would be interpreted relative to **the
launcher process's cwd**:

| Value | Without normalization | With normalization |
|---|---|---|
| `dir: /abs/path/flow` | works | works (`resolve()` also removes `..` and symlinks) |
| `dir: runs/<id>/flow` | works only if `hiker run` is launched from the repo root | anchored to the run directory (note: the meaning changes) |
| `dir: flow` | never found | **recommended** |
| `dir: ~/myflow` | a literal `~` directory | expanded |

Without normalization the failure is a `FileNotFoundError` saying the flow is
missing `.../flow.py` - which looks like a broken flow but is only a different
base path.

It is anchored to the run directory rather than the repo root because the use
case is "the run directory carries its own flow". With `dir: flow`, **the flow copy travels with the run directory**; record image IDs, skill revisions and CLI versions separately for reproduction. The invariants are pinned by the
`test_normalize_flow_dir_*` tests in `tests/test_plan.py` (including one that
deliberately sets the cwd elsewhere).

### 4.2 Why copy the whole flow instead of symlinking `flow.py`

A symlink would fork only `prompts/` and share the in-repo `flow.py`. That
looks cheaper, but it turns `flow.py` into an **external mutable dependency**:
once a bug is fixed in the repo, the run directory still appears to hold "the
same flow" but no longer does. In a controlled experiment that is the worst
kind of contamination, because it leaves no trace. A full copy preserves the exact flow code and prompts used at launch.

Two related facts:

- **`runs/` is entirely gitignored.** The flow copy is not in git; keep the run
  directory when archiving.
- **Don't edit `task/SPEC.md`**: `provider.materialize()` rewrites it
  unconditionally on every `hiker run`. Also, instructions placed in the middle
  of SPEC.md are often not followed by agents. **Strategic instructions belong
  in the round prompt.**

### 4.3 Limits of this approach

Forking is copy-paste inheritance: five experiments mean five copies;
improvements to the in-repo flow do not flow back, and shared parts must be
changed five times. It suits one-off constraints for a single experiment, not
systematic management of prompt layers. That would need a `run.yaml` -> prompt
variable channel in `render()`, which does not exist yet.

### 4.4 Bringing a run-specific copy into the repo: `flows/<group>/<name>/`

The run's own copy lives in `runs/<id>/flow/`, and `runs/` is not in git
(section 4.2), so it disappears on another machine. To reproduce elsewhere,
copy it verbatim into a group directory under `flows/`. For example:

```
flows/ralph_loop_variants/
+- README.md                 origin, lines to change per machine, run.yaml without machine-specific items
+- cute-only/                flow.py + prompts/round.md
+- lower-...-prompt/ x3      flow.py = basic's; stage gates are written in the prompt
+- lower-...-script/ x3      flow.py = ralph_loop_staged + stages.json; the flow enforces stage changes
+- ... (nine in total)
```

Two ways to use a copy once it is in the repo:

| run.yaml | Effect |
|---|---|
| `flow: {name: ralph_loop_variants/cute-only}` | Runs the in-repo copy directly. Active runs read prompt changes on the next round (section 1.3) |
| `cp -r flows/ralph_loop_variants/cute-only runs/<id>/flow`, then `flow: {name: ralph_loop_variants/cute-only, dir: flow}` | **Recommended**: freeze it again as the run's own copy; machine-specific prompt edits go only into that copy |

Rules:

- **A copy brought into the repo is frozen** and does not follow changes to
  the original flow: bug fixes in the original are not synced, because what
  you want to reproduce is the version that actually ran (the argument of
  section 4.2 in reverse).
- Machine-specific facts hard-coded in a prompt (number of GPUs, architecture,
  compile target, whether performance counters are available) must be listed
  with line numbers in the group README, to be edited in the run copy when
  changing machines.
- Don't put a `flow.py` in the group directory itself, or it becomes a flow;
  README and other notes are fine.
- Flow invariant tests cover group directories recursively via
  `rglob("flow.py")` (`tests/test_flow_prompts.py` / `tests/test_flow_base.py`),
  so imported copies must pass them too. `test_all_flows_use_round_timeout`
  counts the total number of flows; update that number when adding or removing
  copies.

## 5. Writing a new flow

This single-agent example uses the first configured agent. It stops on convergence,
repeated infrastructure failures or budget exhaustion. The SDK handles timeouts,
backoff and accounting.

### Create the flow

From the repository root, run `mkdir -p flows/my_flow/prompts`. Save the following
as `flows/my_flow/flow.py`. Define exactly one `Flow` subclass in this file.

```python
from hiker import util
from hiker.flow import Flow, TaskHandle


class MyFlow(Flow):
    name = "my_flow"

    def run(self, task: TaskHandle) -> None:
        task.ensure_state("STATE.md", "# Progress\n")
        agent = task.agents[0]
        failure_limit = int(self.cfg.get("max_infra_streak", 5))
        round_number = 0
        while task.budget.remaining > self.min_round_secs:
            round_number += 1
            timeout = self.round_timeout(task)
            prompt = task.render(
                "round.md",
                ROUND=round_number,
                AGENT_NAME=agent.name,
                ROUND_HUMAN=util.human_secs(timeout),
            )
            task.round(agent, prompt, timeout=timeout)
            if task.idle_streak >= self.max_idle:
                return task.finish("converged")
            if agent.fail_streak >= failure_limit:
                return task.finish("infra_failure")
        task.finish("budget_exhausted")
```

Save the matching template as `flows/my_flow/prompts/round.md`.

```text
You are {{AGENT_NAME}} in round {{ROUND}}. This round is limited to {{ROUND_HUMAN}}.
The task has {{REMAINING_HUMAN}} left out of {{BUDGET_HUMAN}}.

Read {{SPEC_PATH}}, the hiker-framework skill and {{STATE_DIR}}/STATE.md.
Work in {{SUBMIT_DIR}}. Test one improvement with hiker selftest and submit
a correct candidate with hiker submit if the quota and interval allow it.
Before this round ends, record the result and next step in {{STATE_DIR}}/STATE.md.

{{SUBMIT_STATUS}}
```

The same `timeout` value sets the driver deadline and the limit shown in the prompt.
If your flow shortens a round at a stage boundary, apply that limit before rendering.

### Configure and check the flow

- Run `hiker new my_flow` and configure at least one agent under `flow.agents`.
  For nested flows, use the full path relative to `flows/`, such as
  `ralph_loop_variants/cute-only`.
- To record custom fields in `flow_result.json`, set `task.flow_extra` to a
  dictionary. The launcher also supports the older `task._solo_tail_seconds`
  field used by `live_weave`.
- Test the schedule with the host-side `script` driver before using a real model.
  [`tools/smoke_flow.py`](../tools/smoke_flow.py) shows how to run a flow with
  a temporary task and no GPU. Its built-in examples cover two specific flows.
- Update the expected flow count in [`tests/test_flow_base.py`](../tests/test_flow_base.py)
  when adding a flow. Check the [prompt tests](../tests/test_flow_prompts.py)
  and the [flow review checklist](../.claude/agents/flow-critic.md), then run
  the [contribution checks](../CONTRIBUTING.md#before-opening-a-pr).

## 6. Known rough edges

- **`cfg` has no schema**: a misspelled flow parameter in `run.yaml`
  (`max_turn` vs `max_turns`) silently falls back to the default.
- **`classes[0]`**: a second `Flow` subclass in one `flow.py` is silently
  ignored.
- **Role-name fallback is implicit**: misspelling `large_model` / `small_model`
  falls back to the last or first agent. Check the chosen roles in `flow.log`.
- **Private fields like `task._solo_tail_seconds`** are a convention, not an
  interface; the launcher reads them by hard-coded name (`task.flow_extra` is
  the generic replacement).
- **Resume works at "skip terminal tasks" granularity, not per round**: after a
  crash, unfinished tasks restart from round 1 (the workspace and ledgers
  remain; what is lost is the round-budget accounting).
