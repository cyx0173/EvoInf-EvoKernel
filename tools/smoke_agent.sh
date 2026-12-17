#!/bin/bash
# Fake agent for smoke tests: calls no model; edits kernel.py by script and runs one
# selftest/submit, to verify the flow -> git -> queue -> broker -> gate chain itself.
# Launched via ScriptDriver; cwd = the task's submit/ directory.
set -u
N=${HIKER_SMOKE_ROUND_FILE:-/tmp/hiker-smoke-round}
i=$(( $(cat "$N" 2>/dev/null || echo 0) + 1 )); echo "$i" > "$N"
echo "[smoke_agent] model=$HIKER_MODEL round=$i cwd=$PWD"
head -3 "$HIKER_PROMPT_FILE"

case "${HIKER_SMOKE_MODE:-edit}" in
  idle)  echo "[smoke_agent] deliberately changing no files this round (tests idle detection)";;
  fail)  echo "API Error: 500 upstream" >&2; exit 1;;
  *)
    # actually change a line: append a comment to kernel.py
    printf '\n# [%s] smoke round %s\n' "$HIKER_MODEL" "$i" >> kernel.py
    echo "[smoke_agent] appended a comment line to kernel.py"
    hiker selftest --quick --msg "smoke r$i" 2>&1 | tail -6
    hiker submit -m "smoke: $HIKER_MODEL round $i" 2>&1 | tail -4
    ;;
esac
