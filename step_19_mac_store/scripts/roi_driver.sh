#!/bin/bash
# Step 19 ROI-checkpoint driver: pay the post-boot -> ROI fast-forward ONCE per kernel, reuse it for every variant.
#
#   Start (waits for Step 17's driver.lock, so it never overlaps the Step 17 queue or roickpt):
#     tmux new-session -d -s step19 $PWD/step_19_mac_store/scripts/roi_driver.sh
#   Status: step_19_mac_store/artifacts/STATUS.md     Log: step_19_mac_store/artifacts/logs/roi_driver.log
#
# Per kernel in scripts/queue.txt:
#   1. ROI checkpoint: reuse Step 17's (artifacts/roi_checkpoints/<k>, read-only) if it exists, else save one
#      here (x86_gapbs_macstore.py --roi-checkpoint-save, variant baseline; MacStoreLink not instantiated).
#   2. Validation (once per kernel saved here): the same point (<k> baseline) run through the full flow and from
#      the checkpoint; IPC difference written to artifacts/roi_ckpt_validation.txt. Over VALID_TOL_PCT it is
#      flagged UNVALIDATED in STATUS.md and the log (runs continue; all variants share the same checkpoint, so
#      variant-to-variant comparisons stay consistent).
#   3. Every queued point: restore -> switch to O3 -> 20M warmup -> measured ROI (ROI_MAX_INSTS).
# Guards (same as Step 17): start a gem5 only with MemAvailable >= 21 GB, /home free >= 5 GB and no other gem5.opt
# of this user running; kill it if MemAvailable < 2 GB or /home free < 2 GB; hang timeout; never deletes
# (incomplete outputs are renamed into artifacts/attempts/). Refuses to start unless the X86_MAC build is OK.
set -u

REPO=${REPO:-$(cd "$(dirname "$(readlink -f "${BASH_SOURCE[0]}")")/../.." && pwd)}
S=$REPO/step_19_mac_store
S17=$REPO/step_17_section2_baselines
A=$S/artifacts
LOGDIR=$A/logs
LOG=$LOGDIR/roi_driver.log
STATUS=$A/STATUS.md
GEM5=$REPO/gem5/build/X86_MAC/gem5.opt
BUILD_STATUS=$REPO/tools/build_gem5_mac.status
CONFIG=$S/scripts/x86_gapbs_macstore.py
QUEUE=$S/scripts/queue.txt
PREBUILT=/home/ssw969/InMem/prebuilt          # read-only (ssw969); never written
BOOT_CKPT=/home/ssw969/InMem/ckpt_nowarmup     # read-only (ssw969); never written
CKPTS=$A/roi_checkpoints
CKPTS17=$S17/artifacts/roi_checkpoints         # read-only reuse
CKPT_RUNS=$A/roi_ckpt_runs
RUNS=$A/runs
FULL_RUNS=$A/runs_fullflow

MEM_START_MB=${MEM_START_MB:-21000}
MEM_KILL_MB=${MEM_KILL_MB:-2048}
DISK_START_MB=${DISK_START_MB:-5120}
DISK_KILL_MB=${DISK_KILL_MB:-2048}
ROI_WARMUP_INSTS=${ROI_WARMUP_INSTS:-20000000}
ROI_MAX_INSTS=${ROI_MAX_INSTS:-100000000}          # GAPBS: same as Step 16/17 (they finish before it except pr)
ROI_MAX_INSTS_STREAM=${ROI_MAX_INSTS_STREAM:-50331648}   # STREAM: exactly 1 iteration (24 insts/elem x 2^21)
SAVE_TIMEOUT_S=${SAVE_TIMEOUT_S:-6600}
FULL_TIMEOUT_S=${FULL_TIMEOUT_S:-7200}
POINT_TIMEOUT_S=${POINT_TIMEOUT_S:-4800}
WAIT_MAX_S=${WAIT_MAX_S:-86400}               # wait (do not skip) for headroom up to 24 h
RSS_KILL_MB=${RSS_KILL_MB:-12000}              # kill our gem5 if it grows past this (zero-page restore: expected far less)
PSI_KILL_PCT=${PSI_KILL_PCT:-10}               # kill our gem5 if host memory pressure "full avg10" >= this (yield before oomd acts)
VALID_TOL_PCT=${VALID_TOL_PCT:-1.0}

export TMPDIR=$A/tmp
export GEM5_RESOURCE_DIR=$S17/artifacts/gem5_resources   # our symlinks to ssw969 resources
mkdir -p "$LOGDIR" "$A/state" "$A/attempts" "$A/tmp" "$CKPTS" "$CKPT_RUNS" "$RUNS" "$FULL_RUNS"

log() { echo "$(date '+%F %T') $*" | tee -a "$LOG"; }
mem_avail_mb() { awk '/MemAvailable/{print int($2/1024)}' /proc/meminfo; }
disk_free_mb() { df -Pm /home | awk 'NR==2{print $4}'; }
psi_full10() { awk '/^full/{split($2,a,"="); printf "%d", a[2]}' /proc/pressure/memory; }
other_gem5() { pgrep -u "$USER" -fc '^[^ ]*gem5\.opt ' || true; }
point_done() { local d=$1; [[ -f $d/status.txt && $(cat "$d/status.txt") == 0 && -f $d/stats.txt ]] \
                 && grep -q 'board.processor.switch' "$d/stats.txt"; }
ipc_of() { awk '$1=="board.processor.switch.core.ipc"{v=$2} END{print v}' "$1/stats.txt" 2>/dev/null; }
ckpt_ok() { [[ -f $1/m5.cpt && ( -f $1/STEP17_ROI_CKPT_OK || -f $1/STEP19_ROI_CKPT_OK ) ]]; }
ckpt_dir() {  # kernel -> checkpoint dir to use (Step 17's if valid, else ours)
    if ckpt_ok "$CKPTS17/$1"; then echo "$CKPTS17/$1"; else echo "$CKPTS/$1"; fi
}
roi_cap() { [[ $1 == stream ]] && echo "$ROI_MAX_INSTS_STREAM" || echo "$ROI_MAX_INSTS"; }
REF17=$S17/artifacts/runs                       # Step 17 full-flow results (read-only reuse as validation references)
prebuilt_of() { [[ -r $S/prebuilt/${1}_roi ]] && echo "$S/prebuilt/${1}_roi" || echo "$PREBUILT/gapbs_${1}_roi"; }
move_aside() {
    local d=$1 reason=$2
    [[ -e $d ]] || return 0
    local dest="$A/attempts/$(basename "$d")__$(date +%Y%m%d_%H%M%S)__$reason"
    mv "$d" "$dest" && log "moved $(basename "$d") -> attempts/$(basename "$dest")"
}
kernels() { awk '!/^#/ && NF==2 {print $1}' "$QUEUE" | awk '!seen[$0]++'; }

write_status() {
    {
        echo "# Step 19 status ($(date '+%F %T'))"
        echo
        echo "State: \`$(cat "$A/state/state.txt" 2>/dev/null)\`"
        echo "MemAvailable: $(mem_avail_mb) MB, /home free: $(disk_free_mb) MB, ROI cap: STREAM $ROI_MAX_INSTS_STREAM, GAPBS $ROI_MAX_INSTS insts"
        echo
        echo "| checkpoint | source | status |"; echo "|---|---|---|"
        local k c; for k in $(kernels); do
            c=$(ckpt_dir "$k")
            echo "| $k | $([[ $c == "$CKPTS17"* ]] && echo "Step 17 (reused)" || echo "Step 19") | $(ckpt_ok "$c" && echo "done ($(du -sh "$c" | cut -f1))" || echo pending) |"
        done
        echo
        echo "| # | kernel | variant | status | IPC | wall (min) |"; echo "|---|---|---|---|---|---|"
        local n=0 v d st ipc w
        while read -r k v; do
            [[ -z ${k:-} || $k == \#* ]] && continue; n=$((n+1)); d=$RUNS/${v}_${k}_g16_n1; ipc=""; w=""
            if point_done "$d"; then st=done; ipc=$(ipc_of "$d")
                w=$(( ($(cat "$d/end_time_epoch.txt") - $(cat "$d/start_time_epoch.txt")) / 60 ))
            elif [[ -d $d ]]; then st="running/incomplete"; else st=queued; fi
            echo "| $n | $k | $v | $st | $ipc | $w |"
        done < "$QUEUE"
        echo
        if [[ -f $A/roi_ckpt_validation.txt ]]; then echo "Validation (full flow vs ROI checkpoint):"; echo '```'; cat "$A/roi_ckpt_validation.txt"; echo '```'; fi
        [[ -f $A/roi_ckpt_validation.txt ]] || echo "Validation: pending (runs after the queue)"
    } > "$STATUS"
}
set_state() { echo "$*" > "$A/state/state.txt"; write_status; }

wait_for_resources() {
    local waited=0 m d g
    while :; do
        m=$(mem_avail_mb); d=$(disk_free_mb); g=$(other_gem5)
        local p; p=$(psi_full10)
        (( m >= MEM_START_MB && d >= DISK_START_MB && g == 0 && p < PSI_KILL_PCT / 2 )) && return 0
        (( waited == 0 )) && log "waiting: MemAvailable=${m}MB (need $MEM_START_MB) disk=${d}MB (need $DISK_START_MB) other_gem5=$g psi_full_avg10=${p}%"
        (( waited >= WAIT_MAX_S )) && return 1
        sleep 60; waited=$((waited + 60))
    done
}

# run_gem5 <outdir> <timeout_s> <args...>: returns 0 ok, 2 guard-killed, other = gem5 status
run_gem5() {
    local out=$1 tmo=$2; shift 2
    mkdir -p "$out"
    date +%s > "$out/start_time_epoch.txt"
    { printf "cmd="; printf "%q " "$GEM5" "--outdir=$out" "$CONFIG" "$@"; echo; } > "$out/host.log"
    timeout "${tmo}s" "$GEM5" "--outdir=$out" "$CONFIG" "$@" >> "$out/host.log" 2>&1 &
    local pid=$! killed="" m dk rss peak=0 minm=999999
    sleep 1; pgrep -u "$USER" -f "gem5.opt --outdir=$out " | while read -r q; do echo 1000 > /proc/$q/oom_score_adj; done 2>/dev/null
    local psi
    while kill -0 $pid 2>/dev/null; do
        sleep 2
        m=$(mem_avail_mb); dk=$(disk_free_mb); psi=$(psi_full10)
        rss=$(pgrep -u "$USER" -f "^[^ ]*gem5.opt --outdir=$out " | head -1 | xargs -r -I{} awk '/VmRSS/{print int($2/1024)}' /proc/{}/status 2>/dev/null)
        (( ${rss:-0} > peak )) && peak=${rss:-0}; (( m < minm )) && minm=$m
        (( m < MEM_KILL_MB )) && killed=memguard
        (( dk < DISK_KILL_MB )) && killed=diskguard
        (( ${rss:-0} > RSS_KILL_MB )) && killed=rssguard
        (( psi >= PSI_KILL_PCT )) && killed=psiguard
        if [[ -n $killed ]]; then
            log "GUARD $killed: MemAvailable=${m}MB disk=${dk}MB gem5_rss=${rss:-?}MB psi_full_avg10=${psi}% -> killing $(basename "$out")"
            pgrep -u "$USER" -f "gem5.opt --outdir=$out " | xargs -r kill; sleep 5
            pgrep -u "$USER" -f "gem5.opt --outdir=$out " | xargs -r kill -9
            wait $pid 2>/dev/null
            echo "$killed" > "$out/guard_kill.txt"; return 2
        fi
    done
    wait $pid; local st=$?
    echo "status=$([[ $st == 0 ]] && echo ok || echo "failed exit_code=$st")" >> "$out/host.log"
    date +%s > "$out/end_time_epoch.txt"; echo "$st" > "$out/status.txt"
    echo "peak_rss_mb=$peak min_mem_available_mb=$minm" > "$out/resource_usage.txt"
    return $st
}

common_args() {  # kernel variant -> same system as the Step 16/17 points
    local k=$1 v=$2 l3=2MiB l3a=16
    [[ $v == inmem_low ]] && { l3=1792KiB; l3a=14; }
    echo --variant "$v" --gapbs-scale 16 --gapbs-trials 1 --gapbs-max-iters 20 --gapbs-kernel "$k" \
         --cpu-mhz 2100 --num-cores 1 --omp-threads 1 --roi-cpu o3 \
         --roi-warmup-insts "$ROI_WARMUP_INSTS" --roi-max-insts "$(roi_cap "$k")" --ruby-directory-tbes 4096 \
         --l1i-size 32KiB --l1i-assoc 8 --l1d-size 48KiB --l1d-assoc 12 --l2-size 2MiB --l2-assoc 16 \
         --l3-size "$l3" --l3-assoc "$l3a" --num-l3-banks 1 \
         --small-memory --fastforward-cpu timing --mmap-noreserve --prebuilt-benchmark "$(prebuilt_of "$k")"
}

# guarded <label> <outdir> <timeout> <args...>: wait for headroom, run, up to 2 attempts
guarded() {
    local label=$1 out=$2 tmo=$3; shift 3
    local attempt rc
    for attempt in 1 2; do
        [[ -e $out ]] && move_aside "$out" incomplete
        wait_for_resources || { log "SKIP $label: no headroom after ${WAIT_MAX_S}s"; return 1; }
        set_state "$label since $(date '+%T')"
        log "START $label (mem=$(mem_avail_mb)MB disk=$(disk_free_mb)MB)"
        run_gem5 "$out" "$tmo" "$@"; rc=$?
        [[ $rc == 0 ]] && return 0
        [[ $rc == 2 ]] && { log "guard kill on $label; backing off 10 min before retry"; sleep 480; }
        log "FAIL $label (rc=$rc); tail of host.log:"; tail -5 "$out/host.log" 2>/dev/null | sed 's/^/        /' | tee -a "$LOG" >/dev/null
        sleep 120
    done
    return 1
}

make_ckpt() {  # kernel
    local k=$1 c; c=$(ckpt_dir "$k")
    ckpt_ok "$c" && return 0
    [[ -e $CKPTS/$k ]] && move_aside "$CKPTS/$k" incomplete_ckpt
    # shellcheck disable=SC2046
    guarded "saving ROI checkpoint $k" "$CKPT_RUNS/$k" "$SAVE_TIMEOUT_S" $(common_args "$k" baseline) \
        --checkpoint-restore "$BOOT_CKPT" --roi-checkpoint-save "$CKPTS/$k" || return 1
    if [[ -f $CKPTS/$k/m5.cpt ]] && grep -q "ROI checkpoint saved" "$CKPT_RUNS/$k/host.log"; then
        # Ruby's saved cache trace panics on restore (RubyPort::drain "event not found"); restore cold instead,
        # the 20M warmup refills the caches (same fix as the boot checkpoint, PROJECT_STATE.md 2.5).
        cp -p "$CKPTS/$k/m5.cpt" "$CKPTS/$k/m5.cpt.orig_with_cache_trace"
        sed -i 's/^cache_trace_size=[0-9]*$/cache_trace_size=0/' "$CKPTS/$k/m5.cpt"
        date '+%F %T' > "$CKPTS/$k/STEP19_ROI_CKPT_OK"
        log "CKPT DONE $k in $(( ($(cat "$CKPT_RUNS/$k/end_time_epoch.txt") - $(cat "$CKPT_RUNS/$k/start_time_epoch.txt")) / 60 )) min, size $(du -sh "$CKPTS/$k" | cut -f1)"
        return 0
    fi
    log "CKPT FAIL $k: no checkpoint written"; return 1
}

run_point() {  # kernel variant
    local k=$1 v=$2 d=$RUNS/${2}_${1}_g16_n1 c; c=$(ckpt_dir "$k")
    point_done "$d" && return 0
    ckpt_ok "$c" || { log "SKIP $k $v: no ROI checkpoint"; return 1; }
    # shellcheck disable=SC2046
    guarded "$k $v (from ROI ckpt)" "$d" "$POINT_TIMEOUT_S" $(common_args "$k" "$v") --roi-checkpoint-restore "$c"
    echo "$v" > "$d/variant.txt" 2>/dev/null
    if point_done "$d"; then
        log "DONE $k $v IPC=$(ipc_of "$d") in $(( ($(cat "$d/end_time_epoch.txt") - $(cat "$d/start_time_epoch.txt")) / 60 )) min"
        write_status; return 0
    fi
    log "FAIL $k $v"; return 1
}

validate() {  # kernel: full-flow <k> baseline vs ROI-ckpt <k> baseline
    local k=$1 f=$FULL_RUNS/baseline_${1}_g16_n1 r=$RUNS/baseline_${1}_g16_n1
    grep -q "^$k " "$A/roi_ckpt_validation.txt" 2>/dev/null && return 0
    # Reuse: Step 17 already ran <k> baseline through the full flow (same system, same 100M cap for GAPBS).
    if [[ $k != stream ]] && point_done "$REF17/baseline_${k}_g16_n1"; then
        f=$REF17/baseline_${k}_g16_n1; log "validation reference for $k: Step 17 full-flow run (reused)"
    elif ! point_done "$f"; then
        # shellcheck disable=SC2046
        guarded "$k baseline (full flow, validation reference)" "$f" "$FULL_TIMEOUT_S" $(common_args "$k" baseline) \
            --checkpoint-restore "$BOOT_CKPT" || return 1
    fi
    run_point "$k" baseline || return 1
    local a b; a=$(ipc_of "$f"); b=$(ipc_of "$r")
    local line; line=$(awk -v k="$k" -v a="$a" -v b="$b" -v t="$VALID_TOL_PCT" 'BEGIN{d=(b-a)/a*100; s=(d<0?-d:d)<=t?"OK":"UNVALIDATED";
        printf "%s baseline full=%.6f roickpt=%.6f rel_diff=%+.3f%% tol=%.1f%% %s", k, a, b, d, t, s}')
    echo "$line" >> "$A/roi_ckpt_validation.txt"
    log "VALIDATION $line"
    [[ $line == *UNVALIDATED* ]] && log "WARNING: $k ROI-checkpoint IPC differs from the full flow by more than ${VALID_TOL_PCT}%; results kept but flagged"
    write_status
}

# ---------------------------------------------------------------- main
[[ ${ROI_DRIVER_LIB:-0} == 1 ]] && return 0   # sourced as a library (run_parallel.sh)
exec 8> "$A/state/driver.lock"
flock -n 8 || { echo "another Step 19 driver is already running (lock held)"; exit 1; }
[[ -x $GEM5 && $(cat "$BUILD_STATUS" 2>/dev/null) == 0 ]] || { log "ERROR X86_MAC build not finished OK ($BUILD_STATUS); not starting"; exit 1; }
log "step19 roi_driver pid=$$ waiting for Step 17's lock"
set_state "waiting for Step 17 driver / roickpt (driver.lock)"
exec 9> "$S17/artifacts/state/driver.lock"
flock 9
log "lock acquired; starting (ROI cap $ROI_MAX_INSTS, warmup $ROI_WARMUP_INSTS)"

# Fastest path to first results: save each kernel's checkpoint just before its first point, run the queue in
# order, and do the (costlier) validations at the end. Results before validation are marked pending in STATUS.md.
declare -A tried
while read -r k v; do
    [[ -z ${k:-} || $k == \#* ]] && continue
    if [[ -z ${tried[$k]:-} ]]; then tried[$k]=1; make_ckpt "$k" || log "no checkpoint for $k; its points will be skipped"; fi
    run_point "$k" "$v"
done < <(cat "$QUEUE")
for k in $(kernels); do ckpt_ok "$(ckpt_dir "$k")" && validate "$k"; done
set_state "finished"
log "roi_driver finished"
