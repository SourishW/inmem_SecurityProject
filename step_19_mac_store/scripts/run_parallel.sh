#!/bin/bash
# Step 19 fast start (2026-12-01, for a first result by 14:00): STREAM ROI checkpoint, then the first PAR STREAM
# points of queue.txt side by side, then the normal serial roi_driver.sh for the rest, then the Step 17 driver.
#
# Possible only because of the zero-page checkpoint-restore patch (gem5/src/mem/physical.cc, X86_MAC build): a
# restore no longer makes the whole 16 GiB guest image resident. Sizing is measured, not assumed: the checkpoint
# save run's peak RSS (P) sets the per-point RSS kill cap (max(4 GB, 2P), at most 8 GB) and the start condition for
# each extra point (MemAvailable >= 2P + 4 GB and memory pressure "full avg10" < PSI_KILL_PCT/2, checked after the
# previous point has run for START_GAP_S). If P > PAR_MAX_PEAK_MB the points run one at a time instead.
# All other guards come from roi_driver.sh (disk, PSI kill, hang timeout, never delete).
set -u
export ROI_DRIVER_LIB=1
export ROI_MAX_INSTS_STREAM=${ROI_MAX_INSTS_STREAM:-50331648}
PAR=${PAR:-3}
START_GAP_S=${START_GAP_S:-150}
PAR_MAX_PEAK_MB=${PAR_MAX_PEAK_MB:-6000}
MEM_START_MB=${MEM_START_MB:-12000}          # first gem5 (checkpoint save) start condition
S19=$(cd "$(dirname "$(readlink -f "${BASH_SOURCE[0]}")")/.." && pwd)
# shellcheck source=roi_driver.sh
source "$S19/scripts/roi_driver.sh"

exec 8> "$A/state/driver.lock"
flock -n 8 || { echo "another Step 19 driver is running"; exit 1; }
[[ -x $GEM5 && $(cat "$BUILD_STATUS" 2>/dev/null) == 0 ]] || { log "ERROR X86_MAC build not OK"; exit 1; }
exec 9> "$S17/artifacts/state/driver.lock"
flock 9
log "run_parallel: lock acquired (PAR=$PAR, STREAM cap $ROI_MAX_INSTS_STREAM)"

make_ckpt stream || { log "run_parallel: no STREAM checkpoint; aborting"; exit 1; }
peak=$(sed -n 's/.*peak_rss_mb=\([0-9]*\).*/\1/p' "$CKPT_RUNS/stream/resource_usage.txt" 2>/dev/null)
peak=${peak:-99999}
log "run_parallel: STREAM checkpoint save peak RSS ${peak} MB"
if (( peak > PAR_MAX_PEAK_MB )); then
    log "run_parallel: peak ${peak} MB > ${PAR_MAX_PEAK_MB} MB -> no parallel points; serial driver"
else
    cap=$(( 2 * peak )); (( cap < 4000 )) && cap=4000; (( cap > 8000 )) && cap=8000
    export RSS_KILL_MB=$cap
    need=$(( 2 * peak + 4000 ))
    log "run_parallel: per-point RSS cap ${cap} MB; extra points need MemAvailable >= ${need} MB"
    other_gem5() { echo 0; }                 # concurrency is controlled here instead
    mapfile -t pts < <(awk '!/^#/ && NF==2 && $1=="stream"' "$QUEUE" | head -n "$PAR")
    pids=()
    for i in "${!pts[@]}"; do
        read -r k v <<< "${pts[$i]}"
        if (( i > 0 )); then
            sleep "$START_GAP_S"
            while :; do
                m=$(mem_avail_mb); p=$(psi_full10)
                (( m >= need && p < PSI_KILL_PCT / 2 )) && break
                log "run_parallel: holding $k $v (MemAvailable ${m} MB, psi ${p}%)"; sleep 30
            done
        fi
        MEM_START_MB=$(( i == 0 ? MEM_START_MB : need ))
        ( run_point "$k" "$v" ) &
        pids+=($!)
        log "run_parallel: launched $k $v (pid $!)"
    done
    wait "${pids[@]}"
    log "run_parallel: parallel points finished"
fi
flock -u 9; flock -u 8
log "run_parallel: handing over to roi_driver.sh (rest of the queue, serial) then the Step 17 driver"
exec env -u ROI_DRIVER_LIB "$S19/scripts/roi_driver.sh"
