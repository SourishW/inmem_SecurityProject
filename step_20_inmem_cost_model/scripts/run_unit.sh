#!/bin/bash
# Run the InMem cost-model unit cases (unit_inmem_cost.py) one at a time.
# Each case is a tiny standalone system (< 1 GB RSS, seconds of runtime).
# Guards: start only with >= 4 GB MemAvailable and >= 3 GB /home free;
# 4 GB virtual-memory cap; 600 s timeout. New outputs go to a fresh
# timestamped directory; nothing is deleted.
set -u
HERE=$(cd "$(dirname "$0")/.." && pwd)
REPO=$(cd "$HERE/.." && pwd)
GEM5=${GEM5:-$REPO/gem5/build/X86/gem5.opt}
OUT=$HERE/artifacts/unit_$(date +%Y%m%d_%H%M%S)
mkdir -p "$OUT"
[[ -x $GEM5 ]] || { echo "no gem5 binary at $GEM5 (set GEM5=...)"; exit 1; }

CASES=${*:-"lat_base lat_host lat_host_mac lat_ctr wr_base wr_cas wr_cas200 rd_base rd_pad025 wr_mac0 memtest"}
for c in $CASES; do
  mem=$(awk '/MemAvailable/{print int($2/1024)}' /proc/meminfo)
  disk=$(df -BM --output=avail /home | tail -1 | tr -dc 0-9)
  if (( mem < 4000 || disk < 3000 )); then
    echo "SKIP $c: mem ${mem} MB, disk ${disk} MB"; continue
  fi
  ( ulimit -v 4000000; timeout 600 nice -n 5 "$GEM5" -re --outdir="$OUT/$c" \
      "$HERE/scripts/unit_inmem_cost.py" --case "$c" ) > /dev/null 2>&1
  echo "$c rc=$?"
done
/usr/bin/python3 -I "$HERE/scripts/check_unit.py" "$OUT"
