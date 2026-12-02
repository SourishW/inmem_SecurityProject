#!/bin/bash
# InMem evaluation runner (step_20_inmem_cost_model). One point per call, guarded.
#
#   run_eval.sh roi-ckpt <kernel>            save the ROI checkpoint for a kernel (once; restores the boot checkpoint
#                                            and fast-forwards to the guest's "ROI begins" hypercall)
#   run_eval.sh run <kernel> <variant>       run one point from that ROI checkpoint
#   run_eval.sh variants                     list variants
#
# kernel: bc pr pr_spmv sssp cc tc stream        variant: see x86_inmem_eval.py (e.g. inmem, inmem_cost, inmem_cost_mac0)
#
# Environment (defaults in brackets):
#   GEM5             gem5 binary built with patches/0001 [<repo>/gem5/build/X86/gem5.opt]
#   BOOT_CKPT        post-boot checkpoint, read-only [/home/ssw969/InMem/ckpt_nowarmup]
#   OUT              output root [<step>/artifacts/eval]
#   ROI_WARMUP_INSTS [20000000]   ROI_MAX_INSTS [100000000]   TIMEOUT_S [6600]
#   MEM_START_MB     start only with this much MemAvailable [21000; ~5000 is enough with patches/0002]
#   MEM_KILL_MB, DISK_KILL_MB    kill the point below these [2048, 2048]   DISK_START_MB [5120]
#
# Never deletes anything: a point directory without DONE is moved aside (<dir>__<timestamp>__incomplete).
set -u
HERE=$(cd "$(dirname "$0")/.." && pwd)
REPO=$(cd "$HERE/.." && pwd)
CONFIG=$HERE/scripts/x86_inmem_eval.py
GEM5=${GEM5:-$REPO/gem5/build/X86/gem5.opt}
BOOT_CKPT=${BOOT_CKPT:-/home/ssw969/InMem/ckpt_nowarmup}
OUT=${OUT:-$HERE/artifacts/eval}
ROI_WARMUP_INSTS=${ROI_WARMUP_INSTS:-20000000}
ROI_MAX_INSTS=${ROI_MAX_INSTS:-100000000}
TIMEOUT_S=${TIMEOUT_S:-6600}
MEM_START_MB=${MEM_START_MB:-21000}; MEM_KILL_MB=${MEM_KILL_MB:-2048}
DISK_START_MB=${DISK_START_MB:-5120}; DISK_KILL_MB=${DISK_KILL_MB:-2048}
PREBUILT=$HERE/prebuilt
S16=$REPO/step_16_gapbs_interleave_ipc/scripts

mem_mb()  { awk '/MemAvailable/{print int($2/1024)}' /proc/meminfo; }
disk_mb() { df -BM --output=avail "$OUT" 2>/dev/null | tail -1 | tr -dc 0-9; }
die() { echo "run_eval: $*" >&2; exit 1; }

binary_of() {  # kernel -> static benchmark binary (built on first use)
    local k=$1 bin=$PREBUILT/${1}_roi
    if [[ ! -x $bin ]]; then
        mkdir -p "$PREBUILT"
        if [[ $k == stream ]]; then
            g++ -O2 -static -fno-tree-loop-distribute-patterns -fno-builtin \
                -o "$bin" "$HERE/scripts/stream_roi.cc" || die "STREAM build failed"
        else
            c++ -O3 -std=c++11 -fopenmp -static -I"$S16" -o "$bin" "$S16/gapbs_${k}_roi.cc" \
                || die "GAPBS $k build failed"
        fi
        strip "$bin"
    fi
    echo "$bin"
}

common_args() {  # kernel variant -> the Step 16/17/19 system
    echo --variant "$2" --gapbs-scale 16 --gapbs-trials 1 --gapbs-max-iters 20 --gapbs-kernel "$1" \
         --cpu-mhz 2100 --num-cores 1 --omp-threads 1 --roi-cpu o3 \
         --roi-warmup-insts "$ROI_WARMUP_INSTS" --roi-max-insts "$ROI_MAX_INSTS" --ruby-directory-tbes 4096 \
         --l1i-size 32KiB --l1i-assoc 8 --l1d-size 48KiB --l1d-assoc 12 --l2-size 2MiB --l2-assoc 16 \
         --l3-size 2MiB --l3-assoc 16 --num-l3-banks 1 \
         --small-memory --fastforward-cpu timing --mmap-noreserve --prebuilt-benchmark "$(binary_of "$1")"
}

guarded() {  # outdir args... : gate, run, watchdog. 0 ok, 2 guard-killed, else gem5 status
    local d=$1; shift
    mkdir -p "$(dirname "$d")"
    if [[ -e $d ]]; then
        [[ -f $d/DONE ]] && { echo "done already: $d"; return 0; }
        mv "$d" "${d}__$(date +%Y%m%d_%H%M%S)__incomplete"
    fi
    local m dk
    m=$(mem_mb); dk=$(disk_mb)
    (( m >= MEM_START_MB && dk >= DISK_START_MB )) || \
        die "not enough headroom: MemAvailable ${m} MB (need $MEM_START_MB), disk ${dk} MB (need $DISK_START_MB)"
    mkdir -p "$d"
    { printf "cmd="; printf "%q " "$GEM5" "--outdir=$d" "$CONFIG" "$@"; echo; } > "$d/host.log"
    timeout "${TIMEOUT_S}s" "$GEM5" "--outdir=$d" "$CONFIG" "$@" >> "$d/host.log" 2>&1 &
    local pid=$! killed=""
    sleep 2; echo 1000 > /proc/$(pgrep -P $pid -f gem5.opt | head -1)/oom_score_adj 2>/dev/null
    while kill -0 $pid 2>/dev/null; do
        m=$(mem_mb); dk=$(disk_mb)
        (( m < MEM_KILL_MB )) && killed="memory (${m} MB available)"
        (( dk < DISK_KILL_MB )) && killed="disk (${dk} MB free)"
        if [[ -n $killed ]]; then
            echo "run_eval: killing point: low $killed" | tee -a "$d/host.log" >&2
            pkill -P $pid; sleep 5; pkill -9 -P $pid; break
        fi
        sleep 10
    done
    wait $pid; local rc=$?
    [[ -n $killed ]] && return 2
    (( rc == 0 )) && touch "$d/DONE"
    return $rc
}

[[ $# -ge 1 ]] || { sed -n 2,19p "$0"; exit 1; }
case $1 in
    variants)
        grep -oE '^(    "[a-z0-9_]+": \{|VARIANTS\["[a-z0-9_]+"\])' "$CONFIG" | grep -oE '[a-z0-9_]+' | grep -v VARIANTS
        grep -oE '\("inmem_[a-z0-9]+", ' "$CONFIG" | grep -oE 'inmem_[a-z0-9]+' ;;
    roi-ckpt)
        [[ $# -eq 2 ]] || die "usage: run_eval.sh roi-ckpt <kernel>"
        [[ -x $GEM5 ]] || die "no gem5 binary at $GEM5"
        [[ -d $BOOT_CKPT ]] || die "no boot checkpoint at $BOOT_CKPT"
        mkdir -p "$OUT"
        guarded "$OUT/roi_ckpt_$2" $(common_args "$2" baseline) \
            --checkpoint-restore "$BOOT_CKPT" --roi-checkpoint-save "$OUT/roi_checkpoints/$2" ;;
    run)
        [[ $# -eq 3 ]] || die "usage: run_eval.sh run <kernel> <variant>"
        [[ -x $GEM5 ]] || die "no gem5 binary at $GEM5"
        c=$OUT/roi_checkpoints/$2
        [[ -d $c ]] || die "no ROI checkpoint for $2; run: run_eval.sh roi-ckpt $2"
        guarded "$OUT/runs/${3}_${2}" $(common_args "$2" "$3") --roi-checkpoint-restore "$c" ;;
    *) die "unknown command $1" ;;
esac
