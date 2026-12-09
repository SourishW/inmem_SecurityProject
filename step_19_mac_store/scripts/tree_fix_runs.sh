#!/bin/bash
# Pause the Step 17 driver (waiting, no gem5 child), smoke-test the tree miss-latency fix, then run the
# tree points through run_extra.sh (same start gating + per-point memory/disk/RSS/PSI guards). The driver
# is resumed on any exit.
set -u
S19=$(cd "$(dirname "$(readlink -f "${BASH_SOURCE[0]}")")/.." && pwd)
DRV=$(pgrep -f "step_17_section2_baselines/scripts/driver.sh$|^/bin/bash scripts/driver.sh$" | head -1)
L=$S19/artifacts/logs/tree_fix_runs.log
log() { echo "$(date '+%F %T') $*" | tee -a "$L"; }
[[ -n $DRV ]] && { kill -STOP "$DRV"; log "paused Step 17 driver pid $DRV"; }
trap '[[ -n $DRV ]] && kill -CONT "$DRV" && log "resumed Step 17 driver pid $DRV"' EXIT
sm=$S19/artifacts/smoke/tree_b4_stream
[[ -e $sm ]] && mv "$sm" "${sm}.pre_miss_latency"
"$S19/artifacts/smoke/run_smoke.sh" >> "$L" 2>&1
n=$(awk '/node[01]_tree\.missPenaltyReads /{s+=$2}END{print s+0}' "$sm/stats.txt" 2>/dev/null)
if [[ $(cat "$sm/status.txt" 2>/dev/null) != 0 || ${n:-0} == 0 ]]; then
    log "SMOKE FAIL (status=$(cat "$sm/status.txt" 2>/dev/null) missPenaltyReads=$n); not launching"; exit 1
fi
log "smoke ok: missPenaltyReads=$n ipc=$(awk '/switch.core.ipc /{print $2}' "$sm/stats.txt")"
"$S19/scripts/run_extra.sh" "stream tree_b4" "stream tree_b6" "stream tree_b4_m80" "bc tree_b4" "bc aes" >> "$L" 2>&1
log "tree fix runs finished"
