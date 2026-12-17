#!/bin/bash
# Check / re-lock GPU clocks. Run once per health check; with no arguments it only looks.
#
# The benchmark authors measured the baselines on SM100 GPUs locked at 1500 MHz.
# A reboot or driver reload can silently clear clock locks and affect comparability.
#
# The graphics clock lock pins both limits, so an idle GPU should sit at the target.
# This script reports memory clocks without changing them.
#
# A workload can pull a busy GPU below the target even with the lock in place.
# GPU leases are exclusive, so evaluations cannot share that GPU with the workload.
# Report a low clock under load without resetting the device or counting a failure.
#
# Usage:
#   bash tools/check_clocks.sh            check only, change nothing (exit 0 = all locked, 1 = some not)
#   bash tools/check_clocks.sh --fix      re-lock any unlocked GPU with `-lgc 1500,1500`
#   bash tools/check_clocks.sh --fix --allow-reset
#                                         if re-locking fails, --gpu-reset GPUs with **no
#                                         processes at all**, then lock again
#
# WARNING: --gpu-reset wipes everything on the GPU. So it is only done on idle GPUs; GPUs
#    with processes are always skipped with a warning -- otherwise running experiments would
#    be interrupted (evaluations / agent selftests all run on the GPUs).
set -uo pipefail
TARGET=${HIKER_LOCK_MHZ:-1500}
FIX=0; ALLOW_RESET=0
for a in "$@"; do
  case "$a" in
    --fix) FIX=1 ;;
    --allow-reset) ALLOW_RESET=1 ;;
    *) echo "unknown argument $a" >&2; exit 2 ;;
  esac
done

# Which GPUs have processes (those cannot be reset): bus_id -> index
busy_idx() {
  local busy=""
  while IFS=, read -r bus _; do
    bus=$(echo "$bus" | tr -d ' ')
    [ -z "$bus" ] && continue
    local i
    i=$(nvidia-smi --query-gpu=index,pci.bus_id --format=csv,noheader \
        | awk -F', ' -v b="$bus" '$2==b{print $1}')
    [ -n "$i" ] && busy="$busy $i"
  done < <(nvidia-smi --query-compute-apps=gpu_bus_id,pid --format=csv,noheader)
  echo "$busy"
}

BUSY=$(busy_idx)
bad=0; fixed=0; failed=""; busy_low=0; held=0
while IFS=, read -r idx cur mem; do
  idx=$(echo "$idx" | tr -d ' '); cur=$(echo "$cur" | tr -d ' MHz')
  mem=$(echo "$mem" | tr -d ' MHz')
  if [ "$cur" = "$TARGET" ]; then continue; fi
  is_busy=$(echo " $BUSY " | grep -c " $idx " || true)
  if [ "$is_busy" -gt 0 ]; then
    # Busy GPU with a low clock: most likely the workload pulled it down, not a lost lock
    # (see the file header). Report only; no change, not counted as a failure.
    busy_low=$((busy_low+1))
    echo "GPU$idx ${cur}MHz (GPU under load; leases are exclusive, official evaluation unaffected -- report only, no reset)"
    continue
  fi
  # A faulty GPU already isolated by tools/hold_gpu.py: its lease is held long-term, so it is
  # already out of the usable pool; don't warn about it again
  if ! python3 - "$idx" <<'PYEOF' 2>/dev/null
import fcntl, sys
try:
    f = open(f"/tmp/hiker-gpu-leases/gpu{sys.argv[1]}.lease", "r+")
    fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB); fcntl.flock(f, fcntl.LOCK_UN)
except OSError:
    sys.exit(1)
PYEOF
  then
    held=$((held+1))
    echo "GPU$idx ${cur}MHz (lease held long-term = isolated from the usable pool, see tools/hold_gpu.py; not counted as a failure)"
    continue
  fi
  bad=$((bad+1))
  echo "GPU$idx clock ${cur}MHz != ${TARGET}MHz (memory ${mem}MHz, GPU idle -> the lock really is gone)"
  [ "$FIX" = 0 ] && continue

  if nvidia-smi -i "$idx" -lgc "$TARGET,$TARGET" >/dev/null 2>&1; then
    echo "  -> re-locked GPU$idx"
    fixed=$((fixed+1))
    continue
  fi
  echo "  -> -lgc failed"
  if [ "$ALLOW_RESET" = 0 ]; then
    echo "     (no --allow-reset given, not doing gpu-reset)"; failed="$failed $idx"; continue
  fi
  echo "     no processes on the GPU, doing --gpu-reset"
  if nvidia-smi -i "$idx" --gpu-reset >/dev/null 2>&1 \
     && nvidia-smi -i "$idx" -lgc "$TARGET,$TARGET" >/dev/null 2>&1; then
    echo "     -> re-locked GPU$idx after reset"; fixed=$((fixed+1))
  else
    echo "     FAILED: reset or re-lock still failing, needs manual handling (may need to reload the nvidia module)"; failed="$failed $idx"
  fi
done < <(nvidia-smi --query-gpu=index,clocks.gr,clocks.mem --format=csv,noheader)

if [ "$bad" = 0 ]; then
  echo "All GPU clocks locked at ${TARGET}MHz$([ "$busy_low" -gt 0 ] && echo "; plus $busy_low busy GPU(s) pulled down by their own load")$([ "$held" -gt 0 ] && echo "; plus $held isolated (hold_gpu.py)")"
  exit 0
fi
echo "$bad GPU(s) not locked; re-locked $fixed this time${failed:+; still failing:$failed}"
[ -n "$failed" ] && exit 1
[ "$FIX" = 1 ] && [ "$fixed" = "$bad" ] && exit 0
exit 1
