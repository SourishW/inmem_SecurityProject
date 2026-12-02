"""Check the InMem cost-model unit cases (run_unit.sh writes <out>/<case>/).

Prints one line per check, then PASS/FAIL counts. Exit code 1 on any FAIL.
"""

import re
import sys
from pathlib import Path

out = Path(sys.argv[1])


def stats(case):
    f = out / case / "stats.txt"
    if not f.exists():
        return None
    d = {}
    for line in f.read_text().splitlines():
        m = re.match(r"^(\S+)\s+([-0-9.eE+naninf]+)", line)
        if m:
            try:
                d[m.group(1)] = float(m.group(2))
            except ValueError:
                pass
    return d


S = {c.name: stats(c.name) for c in out.iterdir() if c.is_dir()}
results = []


def check(name, ok, detail):
    results.append(ok)
    print(f"{'PASS' if ok else 'FAIL'}  {name}: {detail}")


def g(case, key, default=0.0):
    s = S.get(case)
    return default if s is None else s.get(key, default)


def rd_lat_ns(case):
    n = g(case, "system.gen.totalReads")
    return g(case, "system.gen.totalReadLatency") / n / 1000 if n else float("nan")


def bw_gbs(case, key):
    sec = g(case, "simSeconds")
    return g(case, key) / sec / 1e9 if sec else float("nan")


if all(S.get(c) for c in ("lat_base", "lat_host", "lat_host_mac", "lat_ctr")):
    b, h, m, ct = (rd_lat_ns(c) for c in ("lat_base", "lat_host", "lat_host_mac", "lat_ctr"))
    check("AES moved to host, not doubled", abs(h - b) < 2.0,
          f"device-side {b:.1f} ns vs host-side {h:.1f} ns")
    check("blocking MAC verify adds 10 ns", abs((m - h) - 10.0) < 1.0,
          f"{m:.1f} - {h:.1f} = {m - h:.1f} ns")
    check("counter-mode AES hidden behind the access", abs((h - ct) - 40.0) < 2.0,
          f"{h:.1f} - {ct:.1f} = {h - ct:.1f} ns saved")
    check("host crypto counted every read",
          g("lat_host", "system.link.cryptoReads") == g("lat_host", "system.gen.totalReads"),
          f"{g('lat_host', 'system.link.cryptoReads'):.0f} decrypted / "
          f"{g('lat_host', 'system.gen.totalReads'):.0f} reads")

if S.get("wr_base") and S.get("wr_cas"):
    wb = bw_gbs("wr_base", "system.gen.bytesWritten")
    wc = bw_gbs("wr_cas", "system.gen.bytesWritten")
    cas = g("wr_cas", "system.mem_ctrl.dram.eccCasWrites")
    wbursts = g("wr_cas", "system.mem_ctrl.dram.writeBursts")
    check("every write burst is a compare-and-swap", cas > 0 and cas == wbursts,
          f"{cas:.0f} CAS / {wbursts:.0f} write bursts")
    print(f"INFO  CAS at 20 ns, sequential writes: {wb:.2f} -> {wc:.2f} GB/s "
          f"({wc / wb:.2f}x; spacing hidden across 8 bank groups)")
    if S.get("wr_cas200"):
        w2 = bw_gbs("wr_cas200", "system.gen.bytesWritten")
        check("CAS spacing is applied (200 ns probe)", w2 < 0.5 * wb,
              f"{wb:.2f} -> {w2:.2f} GB/s")
    check("CAS off: no CAS writes", g("wr_base", "system.mem_ctrl.dram.eccCasWrites") == 0,
          f"{g('wr_base', 'system.mem_ctrl.dram.eccCasWrites'):.0f}")

if S.get("rd_base") and S.get("rd_pad025"):
    rb = bw_gbs("rd_base", "system.gen.bytesRead")
    rp = bw_gbs("rd_pad025", "system.gen.bytesRead")
    cap = 64 / 14.528  # GB/s: one pad block per 14.528 ns
    stall = g("rd_pad025", "system.mem_ctrl.dram.eccPadStallTicks")
    check("pad throughput caps read bandwidth", rp <= cap * 1.02 and rp < rb,
          f"{rb:.2f} -> {rp:.2f} GB/s (cap {cap:.2f})")
    check("pad stalls recorded", stall > 0, f"{stall:.0f} ticks")
    check("pad limit off: no stalls", g("rd_base", "system.mem_ctrl.dram.eccPadStallTicks") == 0,
          f"{g('rd_base', 'system.mem_ctrl.dram.eccPadStallTicks'):.0f}")

if S.get("wr_mac0"):
    f = g("wr_mac0", "system.link.macFetches")
    wm = g("wr_mac0", "system.link.writeMisses")
    rbursts = g("wr_mac0", "system.mem_ctrl.dram.readBursts")
    check("store of 0 entries: every write fetches", f > 0 and f == wm,
          f"{f:.0f} fetches / {wm:.0f} write misses")
    check("each fetch is one DRAM read burst (<= 64 in flight at exit)",
          0 <= f - rbursts <= 64,
          f"{rbursts:.0f} read bursts / {f:.0f} fetches")

mt = out / "memtest" / "simout.txt"
if not mt.exists():
    mt = out / "memtest" / "simout"
if mt.exists():
    txt = mt.read_text()
    ok = "maximum number of loads" in txt and "panic" not in txt.lower()
    check("MemTest through all features (data correct)", ok,
          next((l for l in txt.splitlines() if l.startswith("EXIT")), "no EXIT line"))
    check("MemTest exercised fetches and held requests",
          g("memtest", "system.link.macFetches") > 0
          and g("memtest", "system.link.heldBehindFetch") > 0,
          f"fetches {g('memtest', 'system.link.macFetches'):.0f}, "
          f"held {g('memtest', 'system.link.heldBehindFetch'):.0f}")

print(f"\n{sum(results)}/{len(results)} PASS")
sys.exit(0 if results and all(results) else 1)
