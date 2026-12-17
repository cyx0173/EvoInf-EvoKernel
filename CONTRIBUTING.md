# Contributing to EvoKernel

This guide covers development, testing and pull requests for EvoKernel. The
[design document](DESIGN.md) explains the architecture and the decisions behind it.

## Before you start

- For anything bigger than a small fix (a new flow, a change to the shared flow layer, a new
  accelerator backend), open an issue or a draft PR first describing the approach. Flows and
  the GPU/submission plumbing share [important constraints](AGENTS.md#preserve-these-boundaries).
- Check [`docs/pitfalls.md`](docs/pitfalls.md) — several "obviously wrong" behaviors are
  documented there as deliberate trade-offs, with the incident that motivated them.

## Coding agents

[AGENTS.md](AGENTS.md) contains repository instructions for Codex and Claude Code.
[Claude Code v2.1.277+](https://code.claude.com/docs/en/memory#agents-md) reads
`AGENTS.md` by default when the project path has no Claude-specific instruction file.
Use v2.1.281 or later with an LLM gateway. For kernel optimization inside a sandbox,
follow the round prompt, `task/SPEC.md` and the [framework skill](skills/hiker-framework/SKILL.md).

## Setting up

Run these commands from the repository root with Python 3.9 or newer and
[`uv`](https://docs.astral.sh/uv/getting-started/installation/). The unit suite
runs without benchmark downloads, Docker or GPUs.

```bash
uv sync --group dev
source .venv/bin/activate
uv pip install ruff
```

If you use pip, activate your virtual environment and run
`python -m pip install -e . pytest pytest-cov pre-commit ruff`.

**Install both Git hooks once per clone.** Git leaves hooks inactive when you clone
the repository. After installing the development tools with either method, run

```bash
pre-commit install --install-hooks -t pre-commit -t pre-push
```

Keep the environment active when committing or pushing so the hooks can find
Ruff and pytest. See [commit and push checks](#commit-and-push-checks) for the
coverage threshold and the [host setup guide](docs/running.md) for real experiments.

## Making a change

- **Keep tests hermetic.** They must only touch tmp dirs, monkeypatch and local git — never
  docker, GPUs, unix sockets, the network or external CLIs. Experiments often run on the same
  machine as the test suite.
- **Keep the relevant documentation current.** Change [the README](README.md)
  when the overview or quick start changes. Keep detailed instructions in the
  matching guide under `docs/`. Update `AGENTS.md` for repository assistants and
  `skills/hiker-framework/SKILL.md` for sandbox guidance. Record design decisions
  in `DESIGN.md` first and new pitfalls in `docs/pitfalls.md`.
- For a flow or prompt change, work through the [flow review checklist](.claude/agents/flow-critic.md)
  before opening the PR. Claude Code users can invoke `flow-critic` directly.
  Check role selection, prompt deadlines, stop conditions and the data used for comparisons.
- Follow the existing code style; don't run `ruff format` (it would reflow hand-laid comment
  line breaks — ruff is lint-only here).

## Before opening a PR

```bash
ruff check .
python -m pytest --cov=hiker --cov-report=term-missing
```

- Lint and the full test suite must pass (the commit hook enforces this).
- Coverage must stay at or above the threshold in `pyproject.toml`
  (`[tool.coverage.report] fail_under`); the push hook enforces this. If you add an
  intentionally-untested module (because it only orchestrates docker/GPUs/sockets), add it to
  `[tool.coverage.run] omit` with a one-line reason, don't just let coverage drop silently.
- Fill in the pull request template (`.github/PULL_REQUEST_TEMPLATE.md`) — it mirrors this
  checklist.

## Commit and push checks

Use Ruff for lint only. Explain new ignores and rule changes in `pyproject.toml`.
Ruff excludes directories named `bench_repo`, `skills` and `runs`, including
`.claude/skills/`. Pass an explicit file path to check an excluded file.

[Local hooks](.pre-commit-config.yaml) use the current environment. Keep it
active for both commit and push. Coverage uses `[tool.coverage.report] fail_under`
in [pyproject.toml](pyproject.toml), currently 85%.

| Stage | Check | On failure |
|---|---|---|
| Commit | Ruff on staged Python files and the full unit suite | Reject |
| Commit | Coverage | Warn |
| Push | Coverage | Reject |

## Scope

Keep PRs focused: one flow, one bug fix, one doc section. Large refactors are easier to review
(and easier to bisect later) split into smaller, self-contained commits.
