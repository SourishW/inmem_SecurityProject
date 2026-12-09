#!/bin/bash
# Zero Ruby's cache_trace_size in each new Step 19 ROI checkpoint as soon as it is marked OK (restoring with the
# trace panics in RubyPort::drain, see README). Keeps the original as m5.cpt.orig_with_cache_trace. Exits when
# every listed kernel's checkpoint is fixed.
C=$(cd "$(dirname "$(readlink -f "${BASH_SOURCE[0]}")")/.." && pwd)/artifacts/roi_checkpoints
L=$(cd "$(dirname "$(readlink -f "${BASH_SOURCE[0]}")")/.." && pwd)/artifacts/logs/roi_driver.log
todo="$*"
while [[ -n ${todo// /} ]]; do
  for k in $todo; do
    f=$C/$k/m5.cpt
    if [[ -f $C/$k/STEP19_ROI_CKPT_OK && -f $f ]]; then
      if grep -q '^cache_trace_size=[1-9]' "$f"; then
        cp -p "$f" "$f.orig_with_cache_trace" && sed -i 's/^cache_trace_size=[0-9]*$/cache_trace_size=0/' "$f"
      fi
      echo "$(date '+%F %T') ckpt fix: $k cache_trace_size -> $(grep -m1 '^cache_trace_size=' "$f")" >> "$L"
      todo=${todo//$k/}
    fi
  done
  sleep 1
done
