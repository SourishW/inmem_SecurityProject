#!/bin/bash
# Step 19 driver (MAC_old store, MODELING_PLAN.md L2): runs scripts/queue.txt one point at a time with the
# gem5/build/X86_MAC binary. Derived from step_17_section2_baselines/scripts/driver.sh (same guards), plus:
#  * Serialised with Step 17: takes Step 17's driver.lock with a BLOCKING flock, so it waits while the Step 17
#    driver or roi_ckpt_driver holds it, and they wait while this runs. Only one gem5 on the host at a time.
#  * Refuses to start unless the X86_MAC build finished OK (tools/build_gem5_mac.status == 0).
#  * Before every point: also waits while ANY gem5.opt of this user is running (belt and braces).
#
#   Start:  tmux new-session -d -s step19 $PWD/step_19_mac_store/scripts/driver.sh
#   Status: cat $PWD/step_19_mac_store/artifacts/STATUS.md
#
# Guarantees (see ../README.md):
#  * Idempotent: a point whose status.txt is 0 and whose stats.txt has ROI (switch-core) stats is DONE and skipped.
#    A point directory that exists but is not DONE (killed, failed, interrupted by reboot) is MOVED (never deleted)
#    to artifacts/attempts/<point>__<timestamp>__<reason> and rerun.
#  * One gem5 at a time (each checkpoint-restore point peaks at ~19 GB RSS on this 30 GB shared host).
#  * Memory guard: start only if MemAvailable >= MEM_START_MB; kill the point if MemAvailable < MEM_KILL_MB,
#    then wait for memory to recover and retry (up to MAX_ATTEMPTS per point per driver invocation).
#  * Disk guard: start only if /home has >= DISK_START_MB free; kill the point if it drops below DISK_KILL_MB.
#  * Reboot guard: do not start a point that would not finish before REBOOT_AT (default: the announced
#    2026-12-01 07:45 CST reboot). After that time has passed the guard is inactive.
#  * Writes nothing outside the repo: TMPDIR and GEM5_RESOURCE_DIR point into artifacts/. Never deletes files.
#  * After every point: re-parse all runs and regenerate the figures (failures there never stop the queue).
set -u

REPO=${REPO:-$(cd "$(dirname "$(readlink -f "${BASH_SOURCE[0]}")")/../.." && pwd)}
S=$REPO/step_19_mac_store
S17=$REPO/step_17_section2_baselines
A=$S/artifacts
RUNS=$A/runs
LOGDIR=$A/logs
LOG=$LOGDIR/driver.log
QUEUE=$S/scripts/queue.txt
RUNNER=$S/scripts/run_macstore_points.sh
PREBUILT=/home/ssw969/InMem/prebuilt          # read-only (ssw969); never written
CKPT=/home/ssw969/InMem/ckpt_nowarmup          # read-only (ssw969); never written
FIGDIR=$REPO/artifacts/figures/mac_store
GEM5_MAC=$REPO/gem5/build/X86_MAC/gem5.opt
BUILD_STATUS=$REPO/tools/build_gem5_mac.status

MEM_START_MB=${MEM_START_MB:-21000}
MEM_KILL_MB=${MEM_KILL_MB:-2048}
DISK_START_MB=${DISK_START_MB:-5120}
DISK_KILL_MB=${DISK_KILL_MB:-2048}
EST_POINT_S=${EST_POINT_S:-3720}               # measured 54-57 min/point; 62 min budget
REBOOT_AT=${REBOOT_AT:-2000-01-01 00:00}       # inactive unless set
REBOOT_MARGIN_S=${REBOOT_MARGIN_S:-300}
POINT_TIMEOUT_S=${POINT_TIMEOUT_S:-6600}       # hang guard (Ruby-warmup-style deadlock): 110 min
MAX_ATTEMPTS=${MAX_ATTEMPTS:-3}
WAIT_MEM_MAX_S=${WAIT_MEM_MAX_S:-5400}         # wait up to 90 min for memory before giving up on a point

export TMPDIR=$A/tmp
export GEM5_RESOURCE_DIR=$S17/artifacts/gem5_resources   # our symlinks to ssw969 resources (read-only)
mkdir -p "$RUNS" "$LOGDIR" "$A/attempts" "$A/tmp" "$A/state" "$FIGDIR"

log() { echo "$(date '+%F %T') $*" | tee -a "$LOG"; }
mem_avail_mb() { awk '/MemAvailable/{print int($2/1024)}' /proc/meminfo; }
disk_free_mb() { df -Pm /home | awk 'NR==2{print $4}'; }
point_dir() { echo "$RUNS/${2}_${1}_g16_n1"; }   # kernel variant -> dir (runner's naming)
is_done() { local d=$1; [[ -f $d/status.txt && $(cat "$d/status.txt") == 0 && -f $d/stats.txt ]] \
              && grep -q 'board.processor.switch' "$d/stats.txt"; }
set_state() { echo "$*" > "$A/state/driver_state.txt"; }

write_status() {
    {
        echo "# Step 19 status ($(date '+%F %T'))"
        echo
        echo "Driver state: \`$(cat "$A/state/driver_state.txt" 2>/dev/null)\`"
        echo "MemAvailable: $(mem_avail_mb) MB, /home free: $(disk_free_mb) MB"
        echo
        echo "| # | kernel | variant | status | wall (min) |"
        echo "|---|---|---|---|---|"
        local n=0 k v   # local: must not clobber run_point's k/v (bash dynamic scoping)
        while read -r k v; do
            [[ -z ${k:-} || $k == \#* ]] && continue; n=$((n+1))
            local d; d=$(point_dir "$k" "$v"); local st="queued" w=""
            if is_done "$d"; then st="done"
                w=$(( ($(cat "$d/end_time_epoch.txt") - $(cat "$d/start_time_epoch.txt")) / 60 ))
            elif [[ -d $d ]]; then st="running/incomplete"; fi
            echo "| $n | $k | $v | $st | $w |"
        done < "$QUEUE"
        echo
        echo "Previous attempts (moved aside, kept): $(ls "$A/attempts" | wc -l)"
        echo "Figures: $FIGDIR"
    } > "$A/STATUS.md"
}

regen_outputs() {
    log "regenerating parsed CSV + figures"
    ( cd "$S/scripts" && /usr/bin/python3 -I "$REPO/step_16_gapbs_interleave_ipc/scripts/parse_gapbs_ipc_stats.py" \
          "$RUNS" --output-root "$A/parsed" ) >> "$LOGDIR/regen.log" 2>&1 || log "WARN parser failed (see regen.log)"
    write_status
}

move_aside() {  # never delete: rename an incomplete/failed point directory into attempts/
    local d=$1 reason=$2
    [[ -d $d ]] || return 0
    local dest="$A/attempts/$(basename "$d")__$(date +%Y%m%d_%H%M%S)__$reason"
    mv "$d" "$dest" && log "moved incomplete point $(basename "$d") -> attempts/$(basename "$dest")"
}

wait_for_resources() {  # returns 0 when there is headroom, 1 on timeout
    local waited=0
    while :; do
        local m d; m=$(mem_avail_mb); d=$(disk_free_mb)
        local g; g=$(pgrep -u "$USER" -fc '^[^ ]*gem5\.opt ' || true)
        if (( m >= MEM_START_MB && d >= DISK_START_MB && g == 0 )); then return 0; fi
        if (( g > 0 && waited == 0 )); then log "waiting: another gem5.opt of $USER is running"; fi
        if (( waited == 0 )); then log "waiting for headroom: MemAvailable=${m}MB (need $MEM_START_MB), disk=${d}MB (need $DISK_START_MB)"; fi
        set_state "waiting_for_headroom mem=${m}MB disk=${d}MB"; write_status
        (( waited >= WAIT_MEM_MAX_S )) && return 1
        sleep 60; waited=$((waited + 60))
    done
}

run_point() {  # kernel variant -> 0 ok, 2 guard-killed (retryable), 1 failed
    local k=$1 v=$2 d; d=$(point_dir "$k" "$v")
    local bin=$S/prebuilt/${k}_roi   # Step 19 binaries (e.g. stream) first, then ssw969 GAPBS (read-only)
    [[ -r $bin ]] || bin=$PREBUILT/gapbs_${k}_roi
    [[ -r $bin ]] || { log "ERROR no prebuilt binary $bin"; return 1; }
    log "START $k $v (mem=$(mem_avail_mb)MB disk=$(disk_free_mb)MB)"
    set_state "running $k $v since $(date '+%T')"; write_status
    # an empty VARIANTS makes the runner fall back to ALL its default variants (happened once, 01:33 run)
    [[ -n $k && -n $v && $d == "$(point_dir "$k" "$v")" ]] || { log "ERROR kernel/variant lost ('$k' '$v'); not launching"; return 1; }
    OUTDIR=$RUNS VARIANTS=$v JOBS=1 GAPBS_SCALE=16 GAPBS_TRIALS=1 GAPBS_KERNEL=$k RUN_PARSER=0 \
    ROI_WARMUP_INSTS=20000000 ROI_MAX_INSTS=100000000 TIMEOUT_SECONDS=$POINT_TIMEOUT_S \
    EXTRA_ARGS="--checkpoint-restore $CKPT --small-memory --fastforward-cpu timing --mmap-noreserve --prebuilt-benchmark $bin" \
        "$RUNNER" >> "$LOGDIR/runner_${k}_${v}.log" 2>&1 &
    local rpid=$! killed=""
    local peak_rss=0 min_mem=999999
    while kill -0 $rpid 2>/dev/null; do
        sleep 10
        local m dk rss; m=$(mem_avail_mb); dk=$(disk_free_mb)
        rss=$(pgrep -u "$USER" -f "^[^ ]*gem5.opt --outdir=$d" | head -1 | xargs -r -I{} awk '/VmRSS/{print int($2/1024)}' /proc/{}/status 2>/dev/null)
        (( ${rss:-0} > peak_rss )) && peak_rss=${rss:-0}
        (( m < min_mem )) && min_mem=$m
        if (( m < MEM_KILL_MB )); then killed="memguard"; fi
        if (( dk < DISK_KILL_MB )); then killed="diskguard"; fi
        if [[ -n $killed ]]; then
            log "GUARD $killed: MemAvailable=${m}MB disk=${dk}MB gem5_rss=${rss:-?}MB -> killing $k $v"
            pgrep -u "$USER" -f "gem5.opt --outdir=$d" | xargs -r kill
            sleep 5; pgrep -u "$USER" -f "gem5.opt --outdir=$d" | xargs -r kill -9
            wait $rpid 2>/dev/null
            echo "$killed peak_rss=${peak_rss}MB min_mem=${min_mem}MB" > "$d/guard_kill.txt" 2>/dev/null
            return 2
        fi
    done
    wait $rpid
    echo "peak_rss_mb=$peak_rss min_mem_available_mb=$min_mem" > "$d/resource_usage.txt" 2>/dev/null
    if is_done "$d"; then
        log "DONE  $k $v in $(( ($(cat "$d/end_time_epoch.txt") - $(cat "$d/start_time_epoch.txt")) / 60 )) min (peak_rss=${peak_rss}MB min_mem=${min_mem}MB)"
        return 0
    fi
    log "FAIL  $k $v: status=$(cat "$d/status.txt" 2>/dev/null || echo none); tail of host.log:"
    tail -5 "$d/host.log" 2>/dev/null | sed 's/^/        /' | tee -a "$LOG" > /dev/null
    return 1
}

# ---------------------------------------------------------------- main
exec 8> "$A/state/driver.lock"
flock -n 8 || { echo "another Step 19 driver is already running (lock held)"; exit 1; }
[[ -x $GEM5_MAC && $(cat "$BUILD_STATUS" 2>/dev/null) == 0 ]] || { log "ERROR X86_MAC build not finished OK ($BUILD_STATUS); not starting"; exit 1; }
log "step19 driver pid=$$ waiting for Step 17's lock ($S17/artifacts/state/driver.lock)"
set_state "waiting for Step 17 driver / roickpt (driver.lock)"; write_status
exec 9> "$S17/artifacts/state/driver.lock"
flock 9
log "driver start pid=$$ (queue=$QUEUE)"
reboot_epoch=$(date -d "$REBOOT_AT" +%s 2>/dev/null || echo 0)
regen_outputs

while read -r k v; do
    [[ -z ${k:-} || $k == \#* ]] && continue
    d=$(point_dir "$k" "$v")
    is_done "$d" && continue
    [[ -d $d ]] && move_aside "$d" "incomplete"
    attempt=0
    while (( attempt < MAX_ATTEMPTS )); do
        attempt=$((attempt + 1))
        now=$(date +%s)
        if (( now < reboot_epoch && now + EST_POINT_S > reboot_epoch - REBOOT_MARGIN_S )); then
            log "REBOOT GUARD: $k $v would not finish before $REBOOT_AT; stopping. Restart the driver after the reboot."
            set_state "stopped_for_reboot (next: $k $v)"; write_status; exit 0
        fi
        if ! wait_for_resources; then
            log "SKIP  $k $v: no memory/disk headroom after ${WAIT_MEM_MAX_S}s"; break
        fi
        run_point "$k" "$v"; rc=$?
        if (( rc == 0 )); then regen_outputs; break; fi
        move_aside "$d" "$([[ $rc == 2 ]] && cat "$d/guard_kill.txt" 2>/dev/null | cut -d' ' -f1 || echo failed)"
        regen_outputs
        log "retrying $k $v (attempt $((attempt + 1))/$MAX_ATTEMPTS) after a 120 s pause"
        sleep 120
    done
done < <(cat "$QUEUE")

set_state "queue_finished"; regen_outputs
log "queue finished"
