#!/bin/bash
# Step 17 ROI-checkpoint driver: build one "ROI begins" checkpoint per GAPBS kernel, then run points from them.
#
#   Start (it WAITS for the main Step 17 driver to finish first; safe to start while that queue runs):
#     tmux new-session -d -s roickpt $PWD/step_17_section2_baselines/scripts/roi_ckpt_driver.sh
#   Status: artifacts/ROI_CKPT_STATUS.md   Log: artifacts/logs/roi_ckpt_driver.log
#
# Why: every non-KVM Step 16 point spends ~42 of its ~51 min fast-forwarding post-boot -> ROI on the timing CPU.
# The guest state at ROI begin is identical for all variants of a kernel (variants differ only in memory-side
# timing and L3 size), so we save it once per kernel (x86_gapbs_roi_ckpt.py --roi-checkpoint-save) and restore
# it for every point (--roi-checkpoint-restore): ~10-12 min per point.
#
# Isolation from the main queue (driver.sh): this script takes driver.sh's lock (artifacts/state/driver.lock)
# with a BLOCKING flock, so it does nothing until the main driver has exited, and while it runs the main driver
# cannot start. It writes only to artifacts/roi_checkpoints/, artifacts/roi_ckpt_runs/, artifacts/runs_roickpt/
# and its own log/status files; never to artifacts/runs/ (which feeds the figures). Nothing is deleted:
# incomplete outputs are renamed into artifacts/attempts/.
#
# Order: BC checkpoint -> validation (bc baseline, bc aes from the checkpoint vs the queue's measured IPC) ->
# remaining checkpoints (pr, pr_spmv) -> scripts/roi_queue.txt points. Same memory/disk guards as driver.sh.
set -u

REPO=${REPO:-$(cd "$(dirname "$(readlink -f "${BASH_SOURCE[0]}")")/../.." && pwd)}
S=$REPO/step_17_section2_baselines
A=$S/artifacts
LOGDIR=$A/logs
LOG=$LOGDIR/roi_ckpt_driver.log
STATUS=$A/ROI_CKPT_STATUS.md
GEM5=$REPO/gem5/build/X86/gem5.opt
CONFIG=$S/scripts/x86_gapbs_roi_ckpt.py
PREBUILT=/home/ssw969/InMem/prebuilt          # read-only (ssw969); never written
BOOT_CKPT=/home/ssw969/InMem/ckpt_nowarmup     # read-only (ssw969); never written
CKPTS=$A/roi_checkpoints
CKPT_RUNS=$A/roi_ckpt_runs
RUNS=$A/runs_roickpt
REF_RUNS=$A/runs
ROI_QUEUE=$S/scripts/roi_queue.txt
CKPT_KERNELS=${CKPT_KERNELS:-"bc pr pr_spmv"}
VALIDATE=${VALIDATE:-"bc:baseline bc:aes"}

MEM_START_MB=${MEM_START_MB:-21000}
MEM_KILL_MB=${MEM_KILL_MB:-2048}
DISK_START_MB=${DISK_START_MB:-5120}
DISK_KILL_MB=${DISK_KILL_MB:-2048}
SAVE_TIMEOUT_S=${SAVE_TIMEOUT_S:-6600}         # post-boot -> ROI fast-forward, ~42 min measured
POINT_TIMEOUT_S=${POINT_TIMEOUT_S:-3000}       # restore + 20M warmup + ROI, expected ~10-12 min
WAIT_MEM_MAX_S=${WAIT_MEM_MAX_S:-5400}

export TMPDIR=$A/tmp
export GEM5_RESOURCE_DIR=$A/gem5_resources
mkdir -p "$LOGDIR" "$A/state" "$A/attempts" "$A/tmp" "$CKPTS" "$CKPT_RUNS" "$RUNS"

log() { echo "$(date '+%F %T') $*" | tee -a "$LOG"; }
mem_avail_mb() { awk '/MemAvailable/{print int($2/1024)}' /proc/meminfo; }
disk_free_mb() { df -Pm /home | awk 'NR==2{print $4}'; }
ckpt_done() { [[ -f $CKPTS/$1/m5.cpt && -f $CKPTS/$1/STEP17_ROI_CKPT_OK ]]; }
point_done() { local d=$1; [[ -f $d/status.txt && $(cat "$d/status.txt") == 0 && -f $d/stats.txt ]] \
                 && grep -q 'board.processor.switch' "$d/stats.txt"; }
move_aside() {
    local d=$1 reason=$2
    [[ -e $d ]] || return 0
    local dest="$A/attempts/roickpt__$(basename "$d")__$(date +%Y%m%d_%H%M%S)__$reason"
    mv "$d" "$dest" && log "moved $(basename "$d") -> attempts/$(basename "$dest")"
}

write_status() {
    {
        echo "# Step 17 ROI-checkpoint status ($(date '+%F %T'))"
        echo
        echo "State: \`$(cat "$A/state/roi_ckpt_state.txt" 2>/dev/null)\`"
        echo "MemAvailable: $(mem_avail_mb) MB, /home free: $(disk_free_mb) MB"
        echo
        echo "| checkpoint | status |"; echo "|---|---|"
        local kk; for kk in $CKPT_KERNELS; do
            echo "| $kk | $(ckpt_done "$kk" && echo "done ($(du -sh "$CKPTS/$kk" | cut -f1))" || echo pending) |"
        done
        echo
        [[ -f $A/roi_ckpt_validation.txt ]] && { echo "Validation:"; echo '```'; cat "$A/roi_ckpt_validation.txt"; echo '```'; }
    } > "$STATUS"
}
set_state() { echo "$*" > "$A/state/roi_ckpt_state.txt"; write_status; }

wait_for_resources() {
    local waited=0 m d
    while :; do
        m=$(mem_avail_mb); d=$(disk_free_mb)
        (( m >= MEM_START_MB && d >= DISK_START_MB )) && return 0
        (( waited == 0 )) && log "waiting for headroom: MemAvailable=${m}MB disk=${d}MB"
        (( waited >= WAIT_MEM_MAX_S )) && return 1
        sleep 60; waited=$((waited + 60))
    done
}

# run_gem5 <outdir> <timeout_s> <args...>: Step 16 runner's output layout (host.log, status.txt, start/end epoch)
# plus the same in-flight memory/disk guard as driver.sh. Returns 0 ok, 2 guard-killed, other = gem5 status.
run_gem5() {
    local out=$1 tmo=$2; shift 2
    mkdir -p "$out"
    date +%s > "$out/start_time_epoch.txt"
    { printf "cmd="; printf "%q " "$GEM5" "--outdir=$out" "$CONFIG" "$@"; echo; } > "$out/host.log"
    timeout "${tmo}s" "$GEM5" "--outdir=$out" "$CONFIG" "$@" >> "$out/host.log" 2>&1 &
    local pid=$! killed="" m dk rss peak=0 minm=999999
    while kill -0 $pid 2>/dev/null; do
        sleep 10
        m=$(mem_avail_mb); dk=$(disk_free_mb)
        rss=$(pgrep -u "$USER" -f "^[^ ]*gem5.opt --outdir=$out " | head -1 | xargs -r -I{} awk '/VmRSS/{print int($2/1024)}' /proc/{}/status 2>/dev/null)
        (( ${rss:-0} > peak )) && peak=${rss:-0}; (( m < minm )) && minm=$m
        (( m < MEM_KILL_MB )) && killed=memguard
        (( dk < DISK_KILL_MB )) && killed=diskguard
        if [[ -n $killed ]]; then
            log "GUARD $killed: MemAvailable=${m}MB disk=${dk}MB -> killing $(basename "$out")"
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

common_args() {  # kernel variant -> identical to driver.sh / the Step 16 runner for that point
    local k=$1 v=$2 l3=2MiB l3a=16
    [[ $v == inmem_low ]] && { l3=1792KiB; l3a=14; }
    echo --variant "$v" --gapbs-scale 16 --gapbs-trials 1 --gapbs-max-iters 20 --gapbs-kernel "$k" \
         --cpu-mhz 2100 --num-cores 1 --omp-threads 1 --roi-cpu o3 \
         --roi-warmup-insts 20000000 --roi-max-insts 100000000 --ruby-directory-tbes 4096 \
         --l1i-size 32KiB --l1i-assoc 8 --l1d-size 48KiB --l1d-assoc 12 --l2-size 2MiB --l2-assoc 16 \
         --l3-size "$l3" --l3-assoc "$l3a" --num-l3-banks 1 \
         --small-memory --fastforward-cpu timing --mmap-noreserve --prebuilt-benchmark "$PREBUILT/gapbs_${k}_roi"
}

make_ckpt() {  # kernel
    local k=$1 out=$CKPT_RUNS/$1 attempt
    ckpt_done "$k" && return 0
    for attempt in 1 2; do
        [[ -e $CKPTS/$k || -e $out ]] && { move_aside "$CKPTS/$k" incomplete_ckpt; move_aside "$out" incomplete_ckpt_run; }
        wait_for_resources || { log "SKIP checkpoint $k: no headroom"; return 1; }
        set_state "saving ROI checkpoint $k since $(date '+%T')"
        log "CKPT START $k (mem=$(mem_avail_mb)MB disk=$(disk_free_mb)MB)"
        # shellcheck disable=SC2046
        run_gem5 "$out" "$SAVE_TIMEOUT_S" $(common_args "$k" baseline) \
            --checkpoint-restore "$BOOT_CKPT" --roi-checkpoint-save "$CKPTS/$k"
        local rc=$?
        if [[ $rc == 0 && -f $CKPTS/$k/m5.cpt ]] && grep -q "ROI checkpoint saved" "$out/host.log"; then
            date '+%F %T' > "$CKPTS/$k/STEP17_ROI_CKPT_OK"
            log "CKPT DONE  $k in $(( ($(cat "$out/end_time_epoch.txt") - $(cat "$out/start_time_epoch.txt")) / 60 )) min, size $(du -sh "$CKPTS/$k" | cut -f1)"
            return 0
        fi
        log "CKPT FAIL  $k (rc=$rc); tail of host.log:"; tail -5 "$out/host.log" | sed 's/^/        /' | tee -a "$LOG" >/dev/null
        sleep 120
    done
    return 1
}

run_point() {  # kernel variant
    local k=$1 v=$2 d=$RUNS/${2}_${1}_g16_n1 attempt
    point_done "$d" && return 0
    ckpt_done "$k" || { log "SKIP $k $v: no ROI checkpoint"; return 1; }
    for attempt in 1 2; do
        [[ -e $d ]] && move_aside "$d" incomplete
        wait_for_resources || { log "SKIP $k $v: no headroom"; return 1; }
        set_state "running $k $v (ROI ckpt) since $(date '+%T')"
        log "START $k $v from ROI checkpoint (mem=$(mem_avail_mb)MB)"
        mkdir -p "$d"; echo "$v" > "$d/variant.txt"
        # shellcheck disable=SC2046
        run_gem5 "$d" "$POINT_TIMEOUT_S" $(common_args "$k" "$v") --roi-checkpoint-restore "$CKPTS/$k"
        if point_done "$d"; then
            log "DONE  $k $v in $(( ($(cat "$d/end_time_epoch.txt") - $(cat "$d/start_time_epoch.txt")) / 60 )) min"
            return 0
        fi
        log "FAIL  $k $v; tail of host.log:"; tail -5 "$d/host.log" | sed 's/^/        /' | tee -a "$LOG" >/dev/null
        sleep 120
    done
    return 1
}

parse_and_validate() {
    ( cd "$S/scripts" && /usr/bin/python3 -I "$REPO/step_16_gapbs_interleave_ipc/scripts/parse_gapbs_ipc_stats.py" \
          "$RUNS" --output-root "$A/parsed_roickpt" ) >> "$LOGDIR/roi_ckpt_regen.log" 2>&1 \
        || log "WARN parser failed (see roi_ckpt_regen.log)"
    /usr/bin/python3 -I - "$A" <<'PY' >> "$LOGDIR/roi_ckpt_regen.log" 2>&1
import csv, sys
from pathlib import Path
a = Path(sys.argv[1])
def load(p):
    try:
        return {(r["gapbs_kernel"], r["variant"]): float(r["ipc"]) for r in csv.DictReader(open(p))}
    except FileNotFoundError:
        return {}
ref, new = load(a / "parsed/gapbs_ipc_results.csv"), load(a / "parsed_roickpt/gapbs_ipc_results.csv")
lines = ["IPC from the ROI checkpoint vs the full Step 16 flow (same kernel/variant):"]
for key in sorted(set(ref) & set(new)):
    lines.append(f"{key[0]:8s} {key[1]:12s} full={ref[key]:.6f} roickpt={new[key]:.6f} "
                 f"rel_diff={(new[key] - ref[key]) / ref[key] * 100:+.3f}%")
(a / "roi_ckpt_validation.txt").write_text("\n".join(lines) + "\n")
print("\n".join(lines))
PY
    write_status
}

# ---------------------------------------------------------------- main
exec 9> "$A/state/driver.lock"
log "roi_ckpt_driver pid=$$ waiting for the main Step 17 driver to release its lock"
set_state "waiting for main driver (driver.lock)"
flock 9
log "lock acquired: main driver not running; starting"

first=${CKPT_KERNELS%% *}
make_ckpt "$first"
for kv in $VALIDATE; do run_point "${kv%%:*}" "${kv##*:}"; done
parse_and_validate
log "validation: $(tr '\n' ' ' < "$A/roi_ckpt_validation.txt")"
for k in $CKPT_KERNELS; do make_ckpt "$k"; done
if [[ -f $ROI_QUEUE ]]; then
    while read -r k v; do
        [[ -z ${k:-} || $k == \#* ]] && continue
        run_point "$k" "$v"; parse_and_validate
    done < <(cat "$ROI_QUEUE")
fi
set_state "finished"
log "roi_ckpt_driver finished"
