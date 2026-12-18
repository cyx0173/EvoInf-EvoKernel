# Bounded semantic-relay workflow

This candidate tests whether explicit, lossy edge memory can reduce the expensive
reacquisition that occurs when fresh kernel-optimization agents see only
`TASK.md` and repository state.

```text
              final 8192 bytes of MODEL_0 stdout + exit metadata
  MODEL_0/high -------------------------------------------------> MODEL_1/max
  experimenter                                                   integrator,
       ^                                                         sole releaser
       |                                                               |
       +---------------------------------------------------------------+
              final 8192 bytes of MODEL_1 stdout + exit metadata
```

Both edges are unconditional after the source process exits. Each edge starts a
fresh CLI invocation, so this is neither session resume nor single-owner
continuation. The controller never parses relay prose to choose an edge. A
failed visit is handed off exactly like a successful visit; exit status changes
only the bounded pause. The receiver must verify every relay claim against the
shared repository.

The relay is deliberately small and lossy. It retains only the last 8192 bytes
of the predecessor's stdout, prefixed with node and exit metadata, in one fixed
file per direction. Files are atomically overwritten, not appended. This bounds
prompt growth and runtime state while preserving the part of a normal agent
response most likely to contain measurements, failures, and a next action.

## Falsifiable token-efficiency hypothesis

Prior evidence favors full implementation actors over elaborate review and
routing machinery: generation 4's service-time child climbed from `1.6047` to
`3.0516` to `6.166100336690081` in `18278796` real tokens, while three more
complex generation 4 candidates produced no authoritative artifact. The frozen
parent eventually reached `17.369495194615535`, but required `467345199` real
tokens. A bounded two-way semantic relay should preserve the productive
high/max actor pairing while reducing repeated source archaeology, duplicated
experiments, and loss of negative results between fresh model sessions.

The mechanism predicts all of the following correctness-passed authoritative
outcomes:

- `all_geomean > 6.166100336690081` before `18278796` cumulative real agent
  tokens;
- `all_geomean > 7.479704217303949` before `29557697` cumulative real agent
  tokens; and
- `all_geomean > 17.369495194615535` before `467345199` cumulative real agent
  tokens.

Reaching a listed token boundary without its strict score improvement falsifies
that claim. Only the external authoritative ledger and real MODEL_0/MODEL_1 session
accounting evaluate the claims. Relay contents, local measurements, process
status, and controller files are not score evidence.

## Exact structural diff from the frozen parent

- Replace `MODEL_0_explorer` (`MODEL_0/max`, generic submit-capable actor) with
  `MODEL_0_experiment_relay` (`MODEL_0/high`, counterfactual experimenter, no submit).
- Replace `MODEL_1_optimizer` (`MODEL_1/max`, generic actor) with
  `MODEL_1_integration_relay` (`MODEL_1/max`, integration and sole-release owner).
- Keep a two-node cycle but replace both TASK-only process-exit edges with
  data-carrying edges. Each atomically transports exit metadata and at most the
  final 8192 bytes of its source node's stdout into the next node's prompt.
- Reduce recurrent MODEL_0 effort from `max` to `high`; retain MODEL_1 at `max`.
- Replace the parent's unbounded generic alternation prompts with complementary
  experiment/integration contracts and a required concise end-of-turn handoff.
- Replace fixed five-second sleeps with two seconds after success and capped
  `5/10/20`-second backoff after consecutive failures.
- Add robust shared-repo resolution, fixed overwrite-only prompt/output/relay
  files, one tracked foreground PID, and HUP/INT/TERM cleanup.

This mutation has no quality or file-change gate, ballot, route selector,
curriculum, phase counter, cadence, artifact-validity join, score ratchet,
history router, session continuation, checkpoint duel, service-time scheduler,
reproducibility handshake, elapsed-engagement allocator, review quorum, or
verification-debt funnel. Its only new control variable is bounded information
transport on unconditional edges.

## Execution and safety contract

`run.sh` resolves `repo/` beneath the cell root, with a current-repository
fallback, and launches every agent from that shared repository. It reads
`TASK.md` from the cell root or repo and writes controller state only beneath
the cell root's `.runs/`. It does not read or write benchmark or judge state.

Only one agent or bounded pause runs at a time. Signals terminate the tracked
child. Prompts confine all edits, tests, commits, and submissions to the shared
repo and existing repository mechanisms; forbid downloads and detached
processes; and forbid edits to task instructions, workflow/workspace files,
benchmarks, judge state, ledgers, datasets, references, baselines, submission
transport, and evaluation harnesses. Workspace timeout, judge budget,
authoritative evaluation, and token accounting remain external.
