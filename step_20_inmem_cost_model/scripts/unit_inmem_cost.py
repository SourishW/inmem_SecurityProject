# Unit test for the InMem cost model (report "Limitation 1").
#
# One generator -> [MacStoreLink] -> one node1-style DDR5 controller. No CXL
# link, no caches, no workload. Each --case isolates one cost:
#
#   lat_base      reads, low rate; AES 40 ns in the memory controller (old)
#   lat_host      reads, low rate; AES 40 ns on the host side (new)
#   lat_host_mac  lat_host + 10 ns blocking MAC verify
#   lat_ctr       lat_host with counter-mode AES (keystream overlaps access)
#   wr_base       writes, saturating, plain DDR5 timing
#   wr_cas        wr_base with ECC-chip compare-and-swap on every write
#   wr_cas200     wr_cas with an extreme 200 ns RMW spacing (checks that the
#                 spacing is applied; 20 ns is hidden by bank-group
#                 interleaving for a sequential stream)
#   rd_base       reads, saturating, no ECC-chip pad limit
#   rd_pad025     rd_base with ECC-chip pad AES at 0.25x the burst rate
#   wr_mac0       writes with a MAC store of 0 entries (every write fetches)
#   memtest       MemTest (functional check) through every feature at once
#
# Run with:  gem5.opt --outdir=<dir> unit_inmem_cost.py --case <case>

import argparse

import m5
from m5.objects import *

p = argparse.ArgumentParser()
p.add_argument("--case", required=True)
p.add_argument("--ticks", type=int, default=200_000_000)  # 200 us
p.add_argument("--tccd-cas", default="20ns")
p.add_argument("--wr-range", type=int, default=64 << 20,
               help="bytes the write generator sweeps")
p.add_argument("--mt-features", default="store,crypto,ecc",
               help="memtest only: subset of store,crypto,ecc")
args = p.parse_args()
c = args.case
mt = set(args.mt_features.split(",")) if c == "memtest" else set()

MEM = AddrRange("256MiB")

system = System()
system.clk_domain = SrcClockDomain(clock="2.1GHz", voltage_domain=VoltageDomain())
system.mem_mode = "timing"
system.mem_ranges = [MEM]

dram = DDR5_4400_4x8(range=MEM)
ctrl = MemCtrl(dram=dram)
ctrl.static_frontend_latency = "10ns"
ctrl.static_backend_latency = "10ns"
ctrl.aes_latency = "40ns" if c == "lat_base" else "0ns"
system.mem_ctrl = ctrl

# ECC chip (device side)
if c in ("wr_cas", "wr_cas200") or "ecc" in mt:
    dram.ecc_cas_on_write = True
    dram.tCCD_L_WR_CAS = "200ns" if c == "wr_cas200" else args.tccd_cas
if c == "rd_pad025" or "ecc" in mt:
    dram.ecc_pad_interval = "14.528ns"  # 4 x tBURST (3.632 ns)
    dram.ecc_pad_depth = 4

# Host side
link = None
if c != "lat_base":
    link = MacStoreLink(visible_range=MEM)
    if c.startswith("lat_") or "crypto" in mt:
        link.crypto_enable = True
        link.aes_latency = "40ns"
        link.aes_block_interval = "0.5ns"
    if c == "lat_host_mac" or "crypto" in mt:
        link.mac_latency = "10ns"
    if c == "lat_ctr":
        link.aes_counter_mode = True
    if c == "wr_mac0" or "store" in mt:
        link.enable = True
        link.entries = 0 if c == "wr_mac0" else 64
        link.fetch_bytes = 64
    system.link = link
    link.mem_side_port = ctrl.port

if c == "memtest":
    # 4 testers share every line (each owns byte <id> of it), so requests
    # to one line overlap a MAC fetch or a write encryption in the link.
    system.xbar = NoncoherentXBar(
        frontend_latency=1, forward_latency=0, response_latency=1, width=64
    )
    system.testers = [
        MemTest(
            max_loads=5000,
            size=0x1000,  # 64 lines per region
            base_addr_1=0x100000,
            base_addr_2=0x400000,
            uncacheable_base_addr=0x800000,
            percent_functional=30,
            percent_uncacheable=0,
            progress_interval=0,
            interval=20,  # MemTest panics above 100 outstanding
        )
        for _ in range(4)
    ]
    for t in system.testers:
        t.port = system.xbar.cpu_side_ports
    system.xbar.mem_side_ports = link.cpu_side_port
else:
    gen = PyTrafficGen()
    system.gen = gen
    gen.port = link.cpu_side_port if link is not None else ctrl.port

root = Root(full_system=False, system=system)
m5.instantiate()

if c != "memtest":
    reads = c.startswith("lat_") or c.startswith("rd_")
    if c.startswith("lat_"):
        period = 300_000  # 300 ns between requests: no queueing
    else:
        period = 1_000  # 1 ns: saturating
    traffic = [
        gen.createLinear(
            args.ticks, 0, args.wr_range if not reads else 64 << 20, 64,
            period, period,
            100 if reads else 0, 0,
        ),
        gen.createExit(0),
    ]
    gen.start(iter(traffic))

ev = m5.simulate(args.ticks * 2)
print(f"EXIT {ev.getCause()} @ {m5.curTick()}")
