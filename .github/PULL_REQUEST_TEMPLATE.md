## What this changes and why

<!-- One or two sentences. Link an issue if there is one. -->

## Scope

- [ ] This PR is focused on one change (one flow, one bug fix, one doc section — not several
      unrelated things bundled together)

## Docs

- [ ] Relevant user guide updated, including `README.md` if the overview or quick start changed
- [ ] `AGENTS.md` updated if instructions for working on the repo changed
- [ ] `skills/hiker-framework/SKILL.md` updated if guidance for sandbox agents changed
- [ ] `DESIGN.md` updated, if this changes the architecture or an invariant
- [ ] A new sharp edge, if you hit one, is recorded in `docs/pitfalls.md`
- [ ] N/A — this PR needs no doc changes

## Checks

- [ ] `ruff check .` passes
- [ ] `python -m pytest --cov=hiker --cov-report=term-missing` passes, coverage did not drop
      below the threshold in `pyproject.toml`
- [ ] New tests are hermetic (tmp dirs / monkeypatch / local git only — no docker, GPUs,
      sockets, network or external CLIs)
- [ ] If this adds or changes a flow: checked against the `flow-critic` review checklist

## Testing

<!-- How did you verify this? A run directory, a specific test, a manual repro. -->
