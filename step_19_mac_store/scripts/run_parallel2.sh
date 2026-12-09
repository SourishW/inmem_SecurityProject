#!/bin/bash
# Step 19 parallel scheduler (2026-12-01 14:15, user request): run everything left in Step 19 side by side, then
# hand the machine to the Step 17 driver for its remaining points.
#
# Takes over from the serial roi_driver.sh (tmux step19) without disturbing its running point:
#   phase A (immediately): jobs the serial driver will not touch for hours -> BC and PR-SPMV ROI checkpoint saves,
#     STREAM full-flow validation run. While they run, the serial driver cannot start anything new (it waits while
#     any other gem5 of ours runs).
#   phase B (after the serial driver's current point is DONE): open both locks and wait on them in a helper, then
#     SIGKILL the (idle, waiting) serial driver; the helper gets the locks before the tmux chain's Step 17
#     driver can (that one uses flock -n and exits). Then: remaining STREAM points, GAPBS points (after their
#     checkpoint), GAPBS validations.
#   end: exec the Step 17 driver (its remaining points; old binary, ~19 GB, it waits for 21 GB itself).
#
# Memory / disk guards (per job, from roi_driver.sh run_gem5, polled every 2 s):
#   kill a gem5 if MemAvailable < MEM_KILL_MB, /home free < DISK_KILL_MB, its RSS > RSS_KILL_MB, or memory
#   pressure "full avg10" >= PSI_KILL_PCT (yield before systemd-oomd); killed points are moved aside, never
#   deleted, and retried after a back-off.
# Start gating (here): at most MAX_PAR of our gem5 at once; a new one starts only if MemAvailable >= START_MEM_MB,
#   /home free >= START_DISK_MB and pressure < PSI_KILL_PCT/2, and at least STAGGER_S after the previous start
#   (so each restore's memory is visible before the next decision).
set -u
export ROI_DRIVER_LIB=1
export ROI_MAX_INSTS_STREAM=${ROI_MAX_INSTS_STREAM:-50331648}
MAX_PAR=${MAX_PAR:-5}
START_MEM_MB=${START_MEM_MB:-9000}
START_DISK_MB=${START_DISK_MB:-5120}
STAGGER_S=${STAGGER_S:-75}
SERIAL_PID=${1:?pid of the serial roi_driver.sh}
WAIT_DONE=${2:-"stream aes"}
export RSS_KILL_MB=${RSS_KILL_MB:-8000}
export MEM_START_MB=$START_MEM_MB
S19=$(cd "$(dirname "$(readlink -f "${BASH_SOURCE[0]}")")/.." && pwd)
# shellcheck source=roi_driver.sh
source "$S19/scripts/roi_driver.sh"
other_gem5() { echo 0; }                      # concurrency is gated here instead
mkdir -p "$A/state/jobs"
LOG_P() { log "par2: $*"; }

ours() { pgrep -u "$USER" -fc "^$GEM5 " || true; }
last_start=0
gate() {  # block until a new gem5 may start
    local m d p n
    while :; do
        m=$(mem_avail_mb); d=$(disk_free_mb); p=$(psi_full10); n=$(ours)
        if (( n < MAX_PAR && m >= START_MEM_MB && d >= START_DISK_MB && p < PSI_KILL_PCT / 2 \
              && $(date +%s) - last_start >= STAGGER_S )); then
            last_start=$(date +%s); return 0
        fi
        sleep 15
    done
}

declare -A JPID
launch() {  # name cmd...
    local name=$1; shift
    gate
    ( "$@"; echo $? > "$A/state/jobs/$name.rc" ) &
    JPID[$name]=$!
    LOG_P "launched $name (ours=$(ours) mem=$(mem_avail_mb)MB disk=$(disk_free_mb)MB psi=$(psi_full10)%)"
}
finished() { [[ -f $A/state/jobs/$1.rc ]]; }
rm -f "$A"/state/jobs/*.rc

# ---------------------------------------------------------------- phase A
LOG_P "start (MAX_PAR=$MAX_PAR START_MEM_MB=$START_MEM_MB RSS_KILL_MB=$RSS_KILL_MB PSI_KILL_PCT=$PSI_KILL_PCT)"
launch ckpt_bc      make_ckpt bc
launch ckpt_pr_spmv make_ckpt pr_spmv
launch val_stream   validate stream

# ---------------------------------------------------------------- phase B: take over from the serial driver
until grep -qE " (DONE|FAIL) $WAIT_DONE " "$LOG" || ! kill -0 "$SERIAL_PID" 2>/dev/null; do sleep 5; done
LOG_P "serial driver's point '$WAIT_DONE' finished; taking over"
exec 8> "$A/state/driver.lock"
exec 9> "$S17/artifacts/state/driver.lock"
( flock 8; flock 9 ) & waiter=$!
sleep 1
kill -KILL "$SERIAL_PID" 2>/dev/null && LOG_P "serial roi_driver.sh (pid $SERIAL_PID) stopped"
wait $waiter
LOG_P "locks acquired (Step 17 driver in the old tmux chain will exit on its flock -n)"
sleep 3
pgrep -af "step_17_section2_baselines/scripts/driver.sh" >/dev/null && LOG_P "WARNING: a Step 17 driver is running"

# remaining queue points; GAPBS points wait for their checkpoint job
while read -r k v; do
    [[ -z ${k:-} || $k == \#* ]] && continue
    point_done "$RUNS/${v}_${k}_g16_n1" && continue
    if [[ $k != stream ]]; then
        until finished "ckpt_$k"; do sleep 20; done
        ckpt_ok "$(ckpt_dir "$k")" || { LOG_P "skip $k $v: no checkpoint"; continue; }
    fi
    launch "pt_${k}_${v}" run_point "$k" "$v"
done < <(cat "$QUEUE")
for k in bc pr_spmv; do
    until finished "ckpt_$k"; do sleep 20; done
    ckpt_ok "$(ckpt_dir "$k")" && launch "val_$k" validate "$k"
done
wait
LOG_P "all Step 19 jobs finished: $(cd "$A/state/jobs" && for f in *.rc; do printf '%s=%s ' "${f%.rc}" "$(cat "$f")"; done)"
set_state "finished (parallel)"
"$S19/../tools/venv/bin/python" -I "$S19/scripts/make_figures.py" >> "$LOGDIR/figures.log" 2>&1
flock -u 9; flock -u 8; exec 8>&- 9>&-
LOG_P "handing over to the Step 17 driver (remaining Step 17 points)"
exec "$S17/scripts/driver.sh"
