#!/bin/bash
# Regenerate the Step 19 STREAM figure whenever a STREAM point finishes (DONE in roi_driver.log). Exits when the
# Step 19 drivers are gone. Log: artifacts/logs/figures.log
R=$(cd "$(dirname "$(readlink -f "${BASH_SOURCE[0]}")")/../.." && pwd)
L=$R/step_19_mac_store/artifacts/logs/roi_driver.log
seen=$(grep -c " DONE stream" "$L")
while pgrep -f "step_19_mac_store/scripts/(run_parallel|roi_driver).sh" >/dev/null; do
  n=$(grep -c " DONE stream" "$L")
  if (( n != seen )); then
    seen=$n
    { echo "$(date '+%F %T') new STREAM result ($n done)"; $R/tools/venv/bin/python -I $R/step_19_mac_store/scripts/make_figures.py; } >> $R/step_19_mac_store/artifacts/logs/figures.log 2>&1
  fi
  sleep 20
done
