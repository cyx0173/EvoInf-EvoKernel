# flame_chase_variants -- the round-robin relay family

Several agents take turns on the same task, strictly serially: round `i` is run by
`agents[i % len(agents)]`. With a single agent the shape degenerates into
`ralph_loop_variants/basic`.

| Directory | Class attribute `name` | Convergence | Infra breaker default |
|---|---|---|---|
| `basic` | `flame_chase` | `idle_streak >= max(max_idle, len(agents))` -> converged | 5 |
| `critic` | `flame_chase_critic` | **none** (idle rounds are only logged) | 30 |

The `flow` field in `flow_result.json` records the configured path, for example
`flame_chase_variants/basic`. The short names above are internal to the Python classes.

`critic` -- formerly `flame_chase_plus` -- is the "use the full working time" variant: the same
scheduling shape, but it only exits on budget exhaustion or the relaxed circuit breaker. Its
`prompts/round.md` additionally pins the hard technical constraints of a comparison batch (CuTe
DSL + IKET, "do not blindly trust earlier rounds", portability to SM100 GPUs) and the per-round
"Constraint compliance this run" observation point; `tests/test_critic_flows.py` pins that
contract, together with the matching `ralph_loop_variants/critic`.

The prompt reads the local GPU architecture from the "Local GPU" line of `SPEC.md`.
The official leaderboard evaluates submissions on SM100 GPUs (`sm_100`).
