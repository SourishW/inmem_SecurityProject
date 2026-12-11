#!/bin/bash
# Step 21: rerun of the Step 17 (GAPBS baselines) and Step 19 (STREAM / MAC_old store / simulated trees) points
# on one binary (gem5 build/X86_MAC = eval_patch 0001 + 0002 + inert tree code) and one method (restore from a
# ROI checkpoint -> O3 -> 20M warmup -> measured ROI), plus the InMem cost-model variants.
#
#   Start / resume (survives SSH and VS Code disconnects; restarting skips finished jobs):
#     tmux new-session -d -s evalrerun $PWD/step_21_eval_rerun/scripts/campaign.sh     (from the repo root)
#   Inputs outside the repo (read-only, overridable): BOOT_CKPT, GAPBS_PREBUILT, GEM5_RES_SRC; see the README.
#   Status: step_21_eval_rerun/artifacts/STATUS.md      Log: step_21_eval_rerun/artifacts/logs/campaign.log
#
# Jobs: scripts/jobs.txt ("ckpt <kernel>" or "<s20|s19> <kernel> <variant>"), launched in file order; a point
# waits for its kernel's checkpoint. Checkpoints for bc / pr_spmv / stream are Step 19's (validated, read-only,
# linked); pr's is saved here.
#
# Guards, per job, polled every 2 s (from Step 19's roi_driver.sh):
#   kill the job if MemAvailable < MEM_KILL_MB, /home free < DISK_KILL_MB, its RSS > RSS_KILL_MB, or memory
#   pressure "full avg10" >= PSI_KILL_PCT (yields long before systemd-oomd or the kernel OOM killer would act).
#   oom_score_adj=1000 on our gem5 so that, if the kernel OOM killer ever runs, it takes our job (which is then
#   retried) and never another user's process.
# Start gate: at most MAX_PAR of our gem5 at once; a new one starts only with MemAvailable >= START_MEM_MB,
#   /home free >= START_DISK_MB, pressure < PSI_KILL_PCT/2, no gem5 build running, and STAGGER_S after the
#   previous start (so its memory is visible before the next decision).
# Failures: a killed or failed job is moved to artifacts/attempts/ (never deleted) and retried, up to
#   MAX_ATTEMPTS, after a back-off. Hang guard: timeout per job. SIGHUP is ignored.
set -u
trap '' HUP

REPO=${REPO:-$(cd "$(dirname "$(readlink -f "${BASH_SOURCE[0]}")")/../.." && pwd)}
S=$REPO/step_21_eval_rerun
A=$S/artifacts
LOG=$A/logs/campaign.log
STATUS=${STATUS:-$A/STATUS.md}   # Step 22 overrides
JOBS=${JOBS:-$S/scripts/jobs.txt}   # Step 22 overrides
GEM5=$REPO/gem5/build/X86_MAC/gem5.opt
CFG20=$REPO/step_20_inmem_cost_model/scripts/x86_inmem_eval.py
CFG19=$REPO/step_19_mac_store/scripts/x86_gapbs_macstore.py        # only for the tree variants (code not in 0001)
BOOT_CKPT=${BOOT_CKPT:-/home/ssw969/InMem/ckpt_nowarmup}            # read-only (ssw969); never written
GAPBS_PREBUILT=${GAPBS_PREBUILT:-/home/ssw969/InMem/prebuilt}      # read-only (ssw969): gapbs_<kernel>_roi
GEM5_RES_SRC=${GEM5_RES_SRC:-/home/ssw969/.cache/gem5}             # read-only (ssw969): kernel + disk images
STREAM_BIN=$REPO/step_19_mac_store/prebuilt/stream_roi              # built from stream_roi.cc if missing
CKPTS=$A/roi_checkpoints
RUNS=$A/runs

MAX_PAR=${MAX_PAR:-5}
START_MEM_MB=${START_MEM_MB:-9000}
START_DISK_MB=${START_DISK_MB:-5120}
STAGGER_S=${STAGGER_S:-90}
MEM_KILL_MB=${MEM_KILL_MB:-2048}
DISK_KILL_MB=${DISK_KILL_MB:-2048}
RSS_KILL_MB=${RSS_KILL_MB:-8000}
PSI_KILL_PCT=${PSI_KILL_PCT:-10}
MAX_ATTEMPTS=${MAX_ATTEMPTS:-3}
ROI_WARMUP_INSTS=20000000
ROI_MAX_INSTS=100000000          # GAPBS (as Step 16/17/19)
ROI_MAX_INSTS_STREAM=50331648    # STREAM (as Step 19: one iteration)
SAVE_TIMEOUT_S=6600
POINT_TIMEOUT_S=4800

export TMPDIR=$A/tmp
export GEM5_RESOURCE_DIR=${GEM5_RESOURCE_DIR:-$REPO/step_17_section2_baselines/artifacts/gem5_resources}   # symlinks to ssw969 resources
mkdir -p "$A/logs" "$A/state/jobs" "$A/attempts" "$A/tmp" "$CKPTS" "$A/roi_ckpt_runs" "$RUNS"

log() { echo "$(date '+%F %T') $*" >> "$LOG"; }
mem_avail_mb() { awk '/MemAvailable/{print int($2/1024)}' /proc/meminfo; }
disk_free_mb() { df -Pm "$REPO" | awk 'NR==2{print $4}'; }
psi_full10() { awk '/^full/{split($2,a,"="); printf "%d", a[2]}' /proc/pressure/memory; }
ours() { pgrep -u "$USER" -fc "^$GEM5 " || true; }
building() { pgrep -u "$USER" -fc '(^|/)scons( |$)' || true; }
pid_of_out() { pgrep -u "$USER" -f "^$GEM5 --outdir=$1 " | head -1; }
ipc_of() { awk '$1=="board.processor.switch.core.ipc"{v=$2} END{print v}' "$1/stats.txt" 2>/dev/null; }
point_done() { local d=$1; [[ -f $d/status.txt && $(cat "$d/status.txt") == 0 && -f $d/stats.txt ]] \
                 && grep -q 'board.processor.switch' "$d/stats.txt"; }
ckpt_ok() { [[ -f $1/m5.cpt && ( -f $1/STEP19_ROI_CKPT_OK || -f $1/STEP21_ROI_CKPT_OK ) ]]; }
prebuilt_of() { [[ $1 == stream ]] && echo "$STREAM_BIN" || echo "$GAPBS_PREBUILT/gapbs_${1}_roi"; }
roi_cap() { [[ $1 == stream ]] && echo "$ROI_MAX_INSTS_STREAM" || echo "$ROI_MAX_INSTS"; }
move_aside() {
    [[ -e $1 ]] || return 0
    local dest="$A/attempts/$(basename "$1")__$(date +%Y%m%d_%H%M%S)__$2"
    mv "$1" "$dest" && log "moved $(basename "$1") -> attempts/$(basename "$dest")"
}

common_args() {  # kernel variant: the Step 16/17/19 system (variant dicts override L3 where they set it)
    echo --variant "$2" --gapbs-scale 16 --gapbs-trials 1 --gapbs-max-iters 20 --gapbs-kernel "$1" \
         --cpu-mhz 2100 --num-cores 1 --omp-threads 1 --roi-cpu o3 \
         --roi-warmup-insts "$ROI_WARMUP_INSTS" --roi-max-insts "$(roi_cap "$1")" --ruby-directory-tbes 4096 \
         --l1i-size 32KiB --l1i-assoc 8 --l1d-size 48KiB --l1d-assoc 12 --l2-size 2MiB --l2-assoc 16 \
         --l3-size 2MiB --l3-assoc 16 --num-l3-banks 1 \
         --small-memory --fastforward-cpu timing --mmap-noreserve --prebuilt-benchmark "$(prebuilt_of "$1")"
}

# run_gem5 <outdir> <timeout_s> <config> <args...>: 0 ok, 2 guard-killed, other = gem5 status
run_gem5() {
    local out=$1 tmo=$2 cfg=$3; shift 3
    mkdir -p "$out"
    date +%s > "$out/start_time_epoch.txt"
    { printf "cmd="; printf "%q " "$GEM5" "--outdir=$out" "$cfg" "$@"; echo; } > "$out/host.log"
    timeout "${tmo}s" "$GEM5" "--outdir=$out" "$cfg" "$@" >> "$out/host.log" 2>&1 &
    local pid=$! killed="" m dk rss psi q peak=0 minm=999999
    sleep 2; q=$(pid_of_out "$out"); [[ -n $q ]] && echo 1000 > /proc/$q/oom_score_adj 2>/dev/null
    while kill -0 $pid 2>/dev/null; do
        sleep 2
        m=$(mem_avail_mb); dk=$(disk_free_mb); psi=$(psi_full10); q=$(pid_of_out "$out")
        rss=$([[ -n $q ]] && awk '/VmRSS/{print int($2/1024)}' /proc/$q/status 2>/dev/null)
        (( ${rss:-0} > peak )) && peak=${rss:-0}; (( m < minm )) && minm=$m
        (( m < MEM_KILL_MB )) && killed=memguard
        (( dk < DISK_KILL_MB )) && killed=diskguard
        (( ${rss:-0} > RSS_KILL_MB )) && killed=rssguard
        (( psi >= PSI_KILL_PCT )) && killed=psiguard
        if [[ -n $killed ]]; then
            log "GUARD $killed: MemAvailable=${m}MB disk=${dk}MB rss=${rss:-?}MB psi=${psi}% -> killing $(basename "$out")"
            pgrep -u "$USER" -f "^$GEM5 --outdir=$out " | xargs -r kill; sleep 5
            pgrep -u "$USER" -f "^$GEM5 --outdir=$out " | xargs -r kill -9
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

job_ckpt() {  # kernel
    local k=$1 out=$A/roi_ckpt_runs/$1
    ckpt_ok "$CKPTS/$k" && return 0
    [[ -e $CKPTS/$k && ! -L $CKPTS/$k ]] && move_aside "$CKPTS/$k" incomplete_ckpt
    move_aside "$out" incomplete
    # shellcheck disable=SC2046
    run_gem5 "$out" "$SAVE_TIMEOUT_S" "$CFG20" $(common_args "$k" baseline) \
        --checkpoint-restore "$BOOT_CKPT" --roi-checkpoint-save "$CKPTS/$k" || return $?
    if [[ -f $CKPTS/$k/m5.cpt ]] && grep -q "ROI checkpoint saved" "$out/host.log"; then
        # Same fix as Step 19: Ruby's saved cache trace panics on restore; restore cold, the warmup refills.
        cp -p "$CKPTS/$k/m5.cpt" "$CKPTS/$k/m5.cpt.orig_with_cache_trace"
        sed -i 's/^cache_trace_size=[0-9]*$/cache_trace_size=0/' "$CKPTS/$k/m5.cpt"
        date '+%F %T' > "$CKPTS/$k/STEP21_ROI_CKPT_OK"
        return 0
    fi
    log "CKPT $k: gem5 exited 0 but no checkpoint written"; return 1
}

job_point() {  # cfgtag kernel variant
    local cfg=$CFG20 k=$2 v=$3 d=$RUNS/${3}_${2}
    [[ $1 == s19 ]] && cfg=$CFG19
    point_done "$d" && return 0
    move_aside "$d" incomplete
    # shellcheck disable=SC2046
    run_gem5 "$d" "$POINT_TIMEOUT_S" "$cfg" $(common_args "$k" "$v") --roi-checkpoint-restore "$CKPTS/$k"
    local rc=$?; echo "$v" > "$d/variant.txt"; return $rc
}

# run_job <name> <job words...>: retries; writes state/jobs/<name>.{rc,attempts}
run_job() {
    local name=$1; shift
    local n rc=1
    for (( n = 1; n <= MAX_ATTEMPTS; n++ )); do
        echo "$n" > "$A/state/jobs/$name.attempts"
        if [[ $1 == ckpt ]]; then job_ckpt "$2"; else job_point "$@"; fi
        rc=$?
        if (( rc == 0 )); then
            if [[ $1 == ckpt ]]; then log "DONE $name ($(du -sh "$CKPTS/$2" | cut -f1))"
            else log "DONE $name IPC=$(ipc_of "$RUNS/${3}_${2}") in $(( ($(cat "$RUNS/${3}_${2}/end_time_epoch.txt") - $(cat "$RUNS/${3}_${2}/start_time_epoch.txt")) / 60 )) min"; fi
            break
        fi
        log "FAIL $name attempt $n (rc=$rc)"
        if (( n < MAX_ATTEMPTS )); then
            (( rc == 2 )) && sleep 480 || sleep 120
            gate_wait   # wait for headroom again before the retry
        fi
    done
    echo "$rc" > "$A/state/jobs/$name.rc"
    write_status
}

gate_ok() {
    local m d p n b
    m=$(mem_avail_mb); d=$(disk_free_mb); p=$(psi_full10); n=$(ours); b=$(building)
    (( n < MAX_PAR && m >= START_MEM_MB && d >= START_DISK_MB && p < PSI_KILL_PCT / 2 && b == 0 ))
}
gate_wait() { until gate_ok; do sleep 15; done; }

job_name() { [[ $1 == ckpt ]] && echo "ckpt_$2" || echo "${2}_${3}"; }

write_status() {
    {
        echo "# Step 21 status ($(date '+%F %T'))"
        echo
        echo "MemAvailable $(mem_avail_mb) MB, /home free $(disk_free_mb) MB, our gem5 running: $(ours) (max $MAX_PAR), psi full avg10 $(psi_full10)%"
        echo
        echo "| # | job | status | attempts | IPC | wall (min) | peak RSS (MB) |"; echo "|---|---|---|---|---|---|---|"
        local i=0 w1 w2 w3 name d st ipc w r
        while read -r w1 w2 w3; do
            [[ -z ${w1:-} || $w1 == \#* ]] && continue
            i=$((i+1)); name=$(job_name "$w1" "$w2" "$w3")
            if [[ $w1 == ckpt ]]; then d=$A/roi_ckpt_runs/$w2; else d=$RUNS/${w3}_${w2}; fi
            ipc=""; w=""; r=""
            if [[ -f $A/state/jobs/$name.rc ]]; then
                [[ $(cat "$A/state/jobs/$name.rc") == 0 ]] && st=done || st="FAILED rc=$(cat "$A/state/jobs/$name.rc")"
            elif [[ -n $(pid_of_out "$d") ]]; then st=running
            elif [[ $w1 == ckpt ]] && ckpt_ok "$CKPTS/$w2"; then st=done
            else st=queued; fi
            [[ $w1 != ckpt && -f $d/stats.txt ]] && ipc=$(ipc_of "$d")
            [[ -f $d/end_time_epoch.txt ]] && w=$(( ($(cat "$d/end_time_epoch.txt") - $(cat "$d/start_time_epoch.txt")) / 60 ))
            [[ -f $d/resource_usage.txt ]] && r=$(sed 's/peak_rss_mb=\([0-9]*\).*/\1/' "$d/resource_usage.txt")
            echo "| $i | $name | $st | $(cat "$A/state/jobs/$name.attempts" 2>/dev/null) | $ipc | $w | $r |"
        done < "$JOBS"
    } > "$STATUS.$BASHPID" && mv "$STATUS.$BASHPID" "$STATUS"
}

# ---------------------------------------------------------------- main
exec 8> "$A/state/campaign.lock"
flock -n 8 || { echo "a Step 21 campaign is already running (lock held)"; exit 1; }
[[ -x $GEM5 ]] || { log "ERROR no gem5 binary at $GEM5"; exit 1; }
log "campaign start pid=$$ (MAX_PAR=$MAX_PAR START_MEM_MB=$START_MEM_MB RSS_KILL_MB=$RSS_KILL_MB PSI_KILL_PCT=$PSI_KILL_PCT)"

# Reuse Step 19's validated checkpoints (read-only links) where they exist; otherwise the "ckpt" jobs save them.
for k in bc pr_spmv stream; do
    src=$REPO/step_19_mac_store/artifacts/roi_checkpoints/$k
    [[ -e $CKPTS/$k || ! -f $src/m5.cpt ]] || ln -s "$src" "$CKPTS/$k"
done
# Inputs a fresh clone lacks: the STREAM binary and the gem5 resource links (the configs also read the numactl
# disk image from ~/.cache/gem5, see the README).
if [[ ! -x $STREAM_BIN ]]; then
    mkdir -p "$(dirname "$STREAM_BIN")"
    g++ -O2 -static -fno-tree-loop-distribute-patterns -fno-builtin -o "$STREAM_BIN" \
        "$REPO/step_19_mac_store/scripts/stream_roi.cc" && strip "$STREAM_BIN" \
        || { log "ERROR building $STREAM_BIN"; exit 1; }
    log "built $STREAM_BIN"
fi
mkdir -p "$GEM5_RESOURCE_DIR"
for r in x86-linux-kernel-6.8.0-52-generic-1.0.0 x86-ubuntu-24.04-20250515.gz x86-ubuntu-24.04-numactl.img; do
    [[ -e $GEM5_RESOURCE_DIR/$r ]] || ln -s "$GEM5_RES_SRC/$r" "$GEM5_RESOURCE_DIR/$r"
done
# A restarted campaign forgets failures and retries them; finished jobs are skipped.
rm -f "$A"/state/jobs/*.rc
write_status

declare -A STARTED
last_start=0
while :; do
    pending=0 launched=0
    while read -r w1 w2 w3; do
        [[ -z ${w1:-} || $w1 == \#* ]] && continue
        name=$(job_name "$w1" "$w2" "$w3")
        [[ -f $A/state/jobs/$name.rc || -n ${STARTED[$name]:-} ]] && continue
        pending=$((pending+1))
        if [[ $w1 == ckpt ]]; then
            ckpt_ok "$CKPTS/$w2" && { echo 0 > "$A/state/jobs/$name.rc"; continue; }
        else
            point_done "$RUNS/${w3}_${w2}" && { echo 0 > "$A/state/jobs/$name.rc"; continue; }
            if [[ -f $A/state/jobs/ckpt_$w2.rc && $(cat "$A/state/jobs/ckpt_$w2.rc") != 0 ]]; then
                echo 3 > "$A/state/jobs/$name.rc"; log "SKIP $name: checkpoint for $w2 failed"; continue
            fi
            ckpt_ok "$CKPTS/$w2" || continue          # waits for its checkpoint
        fi
        (( $(date +%s) - last_start >= STAGGER_S )) && gate_ok || break
        if [[ $w1 == ckpt ]]; then d=$A/roi_ckpt_runs/$w2; else d=$RUNS/${w3}_${w2}; fi
        if [[ -n $(pid_of_out "$d") ]]; then log "SKIP $name: a gem5 for it is already running"; STARTED[$name]=1; continue; fi
        STARTED[$name]=1; last_start=$(date +%s); launched=1
        ( run_job "$name" $w1 $w2 $w3 ) < /dev/null &
        log "START $name (ours=$(ours) mem=$(mem_avail_mb)MB disk=$(disk_free_mb)MB psi=$(psi_full10)%)"
        break
    done < "$JOBS"
    write_status
    # finished when every job has an rc file
    left=0
    while read -r w1 w2 w3; do
        [[ -z ${w1:-} || $w1 == \#* ]] && continue
        [[ -f $A/state/jobs/$(job_name "$w1" "$w2" "$w3").rc ]] || left=$((left+1))
    done < "$JOBS"
    (( left == 0 )) && break
    (( launched )) || sleep 15
done
wait
fails=$(grep -L '^0$' "$A"/state/jobs/*.rc 2>/dev/null | xargs -r -n1 basename | sed 's/\.rc$//' | tr '\n' ' ')
log "campaign finished; failed jobs: ${fails:-none}"
echo "finished $(date '+%F %T'); failed: ${fails:-none}" > "$A/state/finished.txt"
write_status
