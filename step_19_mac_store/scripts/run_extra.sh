#!/bin/bash
# Run extra Step 19 points ("<kernel> <variant>" ...) from their ROI checkpoints alongside the parallel scheduler,
# with the same start gating (MAX_PAR of our gem5, MemAvailable, disk, memory pressure, stagger) and the same
# per-point guards (roi_driver.sh run_gem5: MemAvailable/disk kill lines, RSS cap, PSI kill, hang timeout,
# never delete). Points already done are skipped. Usage: run_extra.sh "stream tree_b4" "stream tree_b6"
set -u
export ROI_DRIVER_LIB=1
export ROI_MAX_INSTS_STREAM=${ROI_MAX_INSTS_STREAM:-50331648}
export RSS_KILL_MB=${RSS_KILL_MB:-8000}
MAX_PAR=${MAX_PAR:-5}
START_MEM_MB=${START_MEM_MB:-9000}
START_DISK_MB=${START_DISK_MB:-5120}
STAGGER_S=${STAGGER_S:-75}
export MEM_START_MB=$START_MEM_MB
S19=$(cd "$(dirname "$(readlink -f "${BASH_SOURCE[0]}")")/.." && pwd)
# shellcheck source=roi_driver.sh
source "$S19/scripts/roi_driver.sh"
[[ $(cat "$BUILD_STATUS" 2>/dev/null) == 0 ]] || { echo "X86_MAC build not OK"; exit 1; }
other_gem5() { echo 0; }
ours() { pgrep -u "$USER" -fc "^$GEM5 " || true; }
last=0
pids=()
for kv in "$@"; do
    read -r k v <<< "$kv"
    point_done "$RUNS/${v}_${k}_g16_n1" && { log "extra: $k $v already done"; continue; }
    while :; do
        m=$(mem_avail_mb); d=$(disk_free_mb); p=$(psi_full10); n=$(ours)
        (( n < MAX_PAR && m >= START_MEM_MB && d >= START_DISK_MB && p < PSI_KILL_PCT / 2 \
           && $(date +%s) - last >= STAGGER_S )) && break
        sleep 15
    done
    last=$(date +%s)
    ( run_point "$k" "$v" ) & pids+=($!)
    log "extra: launched $k $v (ours=$(ours) mem=$(mem_avail_mb)MB)"
done
wait "${pids[@]}"
"$S19/../tools/venv/bin/python" -I "$S19/scripts/make_figures.py" >> "$LOGDIR/figures.log" 2>&1
log "extra: finished $*"
