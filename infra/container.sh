#!/bin/bash
# Run on the [host]: bash infra/container.sh <run-id> [create|destroy|name]
#
# Manually manage the agent workspace container of a run. **Normally you never run this by
# hand** - `hiker run` creates the per-run container at run start and destroys it at the end
# (including on errors); see src/hiker/infra/container.py. This script is only a thin
# host-side wrapper around that logic, for debugging / starting a container afterwards to
# inspect the scene.
#
# Differences from the old version:
#   * One container per run, named hiker-run-<first 12 of sha1 of the run dir> (deterministic,
#     traceable, reusable).
#   * claude / codex / node are baked into the image hiker-agent:<version> (default in
#     gpu_runner/runner.py DEFAULT_AGENT_IMAGE; build via infra/Dockerfile); no more
#     bind-mounted binaries, no more downloads after the container is created.
#   * The skills are in-repo submodules (skills/*), mounted from $LAB/skills.
#   * Runs cannot see each other: $LAB/runs is masked with an empty dir; only this run's dir is mounted back.
#
# The security boundary is unchanged and may only shrink: **no GPU, no docker.sock**; compute only via /var/run/hiker/gpu.sock.
set -u
RUN_ID=${1:?usage: bash infra/container.sh <run-id> [create|destroy|name]}
ACTION=${2:-create}
LAB=$(cd "$(dirname "$0")/.." && pwd)
RUN_DIR=$LAB/runs/$RUN_ID

[ -d "$RUN_DIR" ] || { echo "no such run directory: $RUN_DIR" >&2; exit 1; }

export PYTHONPATH=${PYTHONPATH:-$LAB/src}
export HIKER_ROOT=${HIKER_ROOT:-$LAB}
PY=$(command -v python3 || command -v python)
exec "$PY" -m hiker.infra.container "$ACTION" "$RUN_DIR"
