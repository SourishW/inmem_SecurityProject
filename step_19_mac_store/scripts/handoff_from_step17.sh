#!/bin/bash
# One-shot hand-off (2026-12-01, user request): let the CURRENT Step 17 point finish, stop the Step 17 driver
# before it starts its next point, then start Step 19 (roi_driver.sh, STREAM cap 50,331,648) in tmux "step19";
# when Step 19 finishes, the same tmux session restarts the Step 17 driver, which skips finished points and runs
# the rest of its queue (= the remaining Step 17 items move to the end).
#
# Safety: the driver is SIGSTOPped (single PID, never its process group) only AFTER it logs DONE/FAIL/GUARD for the
# current point, i.e. after the point's runner and gem5 have exited. The driver needs several seconds (re-parse,
# figures) before it could launch another point; this script polls the log every 0.2 s. If a new Step 17 gem5
# appeared anyway, it is killed and its directory moved (never deleted) to artifacts/attempts/.
set -u
REPO=${REPO:-$(cd "$(dirname "$(readlink -f "${BASH_SOURCE[0]}")")/../.." && pwd)}
S17=$REPO/step_17_section2_baselines
S19=$REPO/step_19_mac_store
DLOG=$S17/artifacts/logs/driver.log
HLOG=$S19/artifacts/logs/handoff.log
DRIVER_PID=${1:?step17 driver pid}
mkdir -p "$S19/artifacts/logs"
log() { echo "$(date '+%F %T') $*" | tee -a "$HLOG"; }

n0=$(wc -l < "$DLOG")
log "watching $DLOG from line $((n0+1)) for the end of the current Step 17 point (driver pid $DRIVER_PID)"
while :; do
    line=$(tail -n +$((n0+1)) "$DLOG" | grep -m1 -E ' (DONE|FAIL|GUARD) ')
    [[ -n $line ]] && break
    kill -0 "$DRIVER_PID" 2>/dev/null || { log "Step 17 driver exited on its own"; line="(driver exited)"; break; }
    sleep 0.2
done
kill -STOP "$DRIVER_PID" 2>/dev/null && log "point ended: '$line' -> Step 17 driver SIGSTOPped"

# let any re-parse/figure child of the driver finish
while pgrep -P "$DRIVER_PID" >/dev/null; do
    if pgrep -P "$DRIVER_PID" -f run_gapbs_ipc_variants >/dev/null; then
        log "WARNING: driver had already launched a new runner; stopping it"
        for r in $(pgrep -P "$DRIVER_PID" -f run_gapbs_ipc_variants); do
            for g in $(pgrep -P "$r"); do pkill -TERM -P "$g" 2>/dev/null; kill -TERM "$g" 2>/dev/null; done
            kill -TERM "$r" 2>/dev/null
        done
        sleep 5; pgrep -u "$USER" -f "build/X86/gem5.opt --outdir=$S17" | xargs -r kill -9
        for d in $(tail -n +$((n0+1)) "$DLOG" | awk '/ START /{print $5"_"$4"_g16_n1"}' | tail -1); do
            [[ -d $S17/artifacts/runs/$d ]] && mv "$S17/artifacts/runs/$d" "$S17/artifacts/attempts/${d}__$(date +%Y%m%d_%H%M%S)__handoff_stopped" \
                && log "moved partial $d to Step 17 attempts/"
        done
        break
    fi
    sleep 0.5
done
kill -KILL "$DRIVER_PID" 2>/dev/null
sleep 1
echo "$(date '+%F %T') driver stopped after this point by user request (hand-off to step_19); remaining queue resumes automatically after Step 19 (tmux step19)" >> "$DLOG"
echo "stopped_for_step19 (resumes after Step 19)" > "$S17/artifacts/state/driver_state.txt"
/usr/bin/python3 -I "$S17/scripts/make_figures.py" >> "$S17/artifacts/logs/regen.log" 2>&1 || true
log "Step 17 driver stopped; gem5 processes now: $(pgrep -u "$USER" -fc '^[^ ]*gem5\.opt ' || true)"

tmux new-session -d -s step19 "ROI_MAX_INSTS_STREAM=50331648 $S19/scripts/roi_driver.sh; $S17/scripts/driver.sh"
log "started tmux step19: roi_driver.sh (STREAM cap 50331648), then Step 17 driver.sh (rest of its queue)"
