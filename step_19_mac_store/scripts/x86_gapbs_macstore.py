#!/usr/bin/env python3
# Copyright (c) 2026
# SPDX-License-Identifier: BSD-3-Clause

"""Run one GAPBS-style interleave IPC point -- Step 19 MAC-store variants (copy of the Step 17 ROI-checkpoint config).

Adds variants inmem_mac{0,32k,128k,256k,1m} (MacStoreLink, MODELING_PLAN.md L2). Requires gem5/build/X86_MAC.

Step 17 docstring follows:

Derived from step_16_gapbs_interleave_ipc/scripts/x86_gapbs_interleave_ipc.py (left untouched; it is used by the
running Step 17 queue). Identical system, variants and ROI protocol, plus two opt-in modes:

  --roi-checkpoint-save DIR     run exactly like Step 16 up to the guest's "ROI begins" hypercall (4), then save a
                                checkpoint there (still on the fast-forward CPU) and exit. One per kernel.
  --roi-checkpoint-restore DIR  restore such a checkpoint and immediately do what the Step 16 ROI handler does:
                                switch to the ROI CPU, reset stats, run --roi-warmup-insts, reset stats, measure
                                until the guest's "after_boot.sh finished" hypercall (3) or --roi-max-insts.
Skips the ~42 min timing-CPU fast-forward (post-boot -> ROI) that dominates every non-KVM point.
Ruby caches are flushed into the checkpoint and re-warmed from its recorded cache trace on restore (the
--roi-warmup-insts window then warms the detailed CPU + caches exactly as in Step 16).
"""

import argparse
import base64
import gzip
import json
from pathlib import Path

import m5

from gem5.coherence_protocol import CoherenceProtocol
from gem5.components.boards.large_mem_x86 import LargeMemoryX86Board
from gem5.components.cachehierarchies.ruby.mesi_three_level_cache_hierarchy import (
    MESIThreeLevelCacheHierarchy,
)
from gem5.components.memory import TwoTierMemory
from gem5.components.processors.cpu_types import CPUTypes
from gem5.components.processors.simple_switchable_processor import (
    SimpleSwitchableProcessor,
)
from gem5.isas import ISA
from gem5.resources.resource import DiskImageResource, obtain_resource
from gem5.simulate.exit_handler import (
    AfterBootExitHandler,
    ExitHandler,
)
from gem5.simulate.exit_event import ExitEvent
from gem5.simulate.simulator import Simulator
from gem5.utils.override import overrides
from gem5.utils.requires import requires


NUMACTL_DISK_IMAGE = Path.home() / ".cache/gem5/x86-ubuntu-24.04-numactl.img"
THIS_DIR = Path(__file__).resolve().parents[2] / "step_16_gapbs_interleave_ipc" / "scripts"
COMMON_HEADER = (THIS_DIR / "gapbs_roi_common.hh").read_text()
GUEST_SCRIPT = (THIS_DIR / "guest_gapbs_ipc.sh").read_text()

KERNEL_SOURCES = {
    "pr_spmv": "gapbs_pr_spmv_roi.cc",
    "pr": "gapbs_pr_roi.cc",
    "bc": "gapbs_bc_roi.cc",
    "sssp": "gapbs_sssp_roi.cc",
    "cc": "gapbs_cc_roi.cc",
    "tc": "gapbs_tc_roi.cc",
    # Step 19: STREAM copy/scale/add/triad (absolute path; Path join keeps it).
    "stream": str(Path(__file__).resolve().parent / "stream_roi.cc"),
}

VARIANTS = {
    "baseline": {
        "aes_latency": "0ns",
        "integrity_mac_enable": False,
        "cxl_extra_data_slots": 0,
    },
    "aes": {
        "aes_latency": "40ns",
        "integrity_mac_enable": False,
        "cxl_extra_data_slots": 0,
    },
    "aes_mac": {
        "aes_latency": "40ns",
        "integrity_mac_enable": True,
        "cxl_extra_data_slots": 0,
    },
    "inmem": {
        "aes_latency": "40ns",
        "integrity_mac_enable": False,
        "cxl_extra_data_slots": 1,
    },
    "inmem_low": {
        "aes_latency": "40ns",
        "integrity_mac_enable": False,
        "cxl_extra_data_slots": 1,
        "l3_size": "1792KiB",
        "l3_assoc": 14,
    },
    # EVALUATION_PLAN.md B3 (TDX/Synergy-style C+I: MAC in ECC bits, no extra
    # request, no extra CXL slot). With 0 ns verify latency B3 is identical to
    # "aes"; this variant is the +10 ns MAC-verify sensitivity point (40+10 ns).
    # Added by step_17_section2_baselines.
    "tdx_ci_v10": {
        "aes_latency": "50ns",
        "integrity_mac_enable": False,
        "cxl_extra_data_slots": 0,
    },
}

# EVALUATION_PLAN.md B4 / B6, simulated (IntegrityTreeMemLink, one tree per node, metadata in a hidden region at
# the top of each node, 64 KiB metadata cache per node = 128 KiB total like the analytic model, MAC in ECC bits).
# Same 40 ns AES as C; no extra CXL slot; needs build/X86_MAC with IntegrityTreeMemLink.
VARIANTS["tree_b4"] = {"aes_latency": "40ns", "integrity_mac_enable": False, "cxl_extra_data_slots": 0,
                       "tree_enable": True, "tree_ctr_per_line": 8, "tree_arity": 8}
VARIANTS["tree_b6"] = {"aes_latency": "40ns", "integrity_mac_enable": False, "cxl_extra_data_slots": 0,
                       "tree_enable": True, "tree_ctr_per_line": 128, "tree_arity": 128}
# sensitivity: pad AES and node MAC checks serialized on one engine (2 x 40 ns after a counter miss)
VARIANTS["tree_b4_m80"] = dict(VARIANTS["tree_b4"], tree_miss_latency="80ns")
# Tree + 10 ns MAC check on every read, charged exactly as B3 (aes_mac) charges it: 50 ns instead of 40 ns in the memory
# controller. Applies to data on both nodes (the tree protects both) and to metadata nodes (their embedded MAC).
VARIANTS["tree_b4_mac"] = dict(VARIANTS["tree_b4"], aes_latency="50ns")
VARIANTS["tree_b6_mac"] = dict(VARIANTS["tree_b6"], aes_latency="50ns")
# Step 22 (correlation with published models): trees at SecDDR's AES latency (40 cyc @ 3.2 GHz = 12.5 ns); the
# pad after a counter miss uses the same engine, so tree_miss_latency follows it.
VARIANTS["tree_b4_a12p5"] = dict(VARIANTS["tree_b4"], aes_latency="12.5ns", tree_miss_latency="12.5ns")
VARIANTS["tree_b6_a12p5"] = dict(VARIANTS["tree_b6"], aes_latency="12.5ns", tree_miss_latency="12.5ns")

# MODELING_PLAN.md L2 (step_19_mac_store): InMem with a finite host-side
# MAC_old store (MacStoreLink, one per CXL channel; needs build/X86_MAC).
# Full L3 like "inmem"; the store is separate. A write whose MAC_old is not
# in the store first fetches it from the device. 256KiB is the same SRAM
# budget InMem(Resize) takes out of the 2 MiB L3 (12.5 %).
for _name, _bytes in (
    ("inmem_mac0", 0),            # nothing cached: every write fetches
    ("inmem_mac32k", 32 << 10),
    ("inmem_mac128k", 128 << 10),
    ("inmem_mac256k", 256 << 10),
    ("inmem_mac1m", 1 << 20),
):
    VARIANTS[_name] = {
        "aes_latency": "40ns",
        "integrity_mac_enable": False,
        "cxl_extra_data_slots": 1,
        "mac_store_enable": True,
        "mac_store_bytes": _bytes,
    }


# Report "Limitation 1" (step_20_inmem_cost_model): InMem with its costs
# modeled instead of only a larger CXL message.
#   - host crypto: AES 40 ns moved from the device memory controller to the
#     host side of the CXL link (pipelined engine, one 16 B block / 0.5 ns),
#     keyed-hash MAC 10 ns checked before the data is used, link pads on the
#     AES engine (one block per transaction);
#   - ECC chip: every write is a MAC compare-and-swap, i.e. a DDR5
#     read-modify-write; same-bank-group write spacing tCCD_L_WR = 20 ns
#     (JESD79-5 value for an RMW second write; verify against JESD79-5C);
#   - ECC-chip pad AES: one block per burst at 1x the burst rate (3.632 ns),
#     4 precomputed pads.
# "inmem_cost" keeps MAC_old in the LLC (report Algorithm 1), so it pays the
# 12.5 % L3 of inmem_low and never fetches; the _mac* variants use a separate
# store and read the whole line on a miss (Algorithm 1 cold write).
_INMEM_COST = {
    "aes_latency": "40ns",
    "integrity_mac_enable": False,
    "cxl_extra_data_slots": 1,
    "l3_size": "1792KiB",
    "l3_assoc": 14,
    "inmem_host_crypto": True,
    "inmem_aes_block_interval": "0.5ns",
    "inmem_mac_latency": "10ns",
    "inmem_mac_verify_blocking": True,
    "inmem_ecc_cas": True,
    "inmem_tccd_l_wr_cas": "20ns",
    "inmem_ecc_pad_interval": "3.632ns",
    "inmem_ecc_pad_depth": 4,
}
VARIANTS["inmem_cost"] = dict(_INMEM_COST)
VARIANTS["inmem_cost_nocas"] = dict(_INMEM_COST, inmem_ecc_cas=False)
VARIANTS["inmem_cost_v0"] = dict(_INMEM_COST, inmem_mac_verify_blocking=False)
VARIANTS["inmem_cost_ctr"] = dict(_INMEM_COST, inmem_aes_counter_mode=True)
VARIANTS["inmem_cost_pad05"] = dict(_INMEM_COST, inmem_ecc_pad_interval="7.264ns")
VARIANTS["inmem_cost_pad025"] = dict(_INMEM_COST, inmem_ecc_pad_interval="14.528ns")
for _name, _bytes in (("inmem_cost_mac0", 0), ("inmem_cost_mac256k", 256 << 10)):
    _v = dict(_INMEM_COST, mac_store_enable=True, mac_store_bytes=_bytes,
              mac_store_fetch_bytes=64)
    del _v["l3_size"], _v["l3_assoc"]  # separate store: full L3
    VARIANTS[_name] = _v

class SmallTwoTierMemory(TwoTierMemory):
    """Reduced-capacity two-tier map for hosts that cannot back 129GiB.

    Channel counts, interleaving granularity, DRAM timings and the shared
    CxlMemLink are all inherited unchanged, so per-node bandwidth and latency
    behaviour is identical to ``TwoTierMemory``. Only guest *capacity*
    shrinks: node0 3GiB low + 5GiB high, node1 8GiB, for a 16GiB guest
    instead of 129GiB.

    This is a host-accommodation, not a model change. It is valid as long as
    the workload's resident set fits comfortably -- a GAPBS scale-19 graph is
    a few hundred MB, so it does. It is NOT valid for capacity-sensitive
    experiments.
    """

    _node0_high_size = "5GiB"
    _node1_start = 0x240000000  # 9GiB: 4GiB + 5GiB node0-high
    _node1_size = "8GiB"


class Step16MESIThreeLevelCacheHierarchy(MESIThreeLevelCacheHierarchy):
    def __init__(self, *args, ruby_directory_tbes: int = 256, **kwargs):
        self._step16_ruby_directory_tbes = ruby_directory_tbes
        super().__init__(*args, **kwargs)

    def incorporate_cache(self, board):
        super().incorporate_cache(board)
        for controller in (
            self._l1_controllers
            + self._l2_controllers
            + self._directory_controllers
        ):
            if hasattr(controller, "number_of_TBEs"):
                controller.number_of_TBEs = self._step16_ruby_directory_tbes


parser = argparse.ArgumentParser()
parser.add_argument(
    "--variant",
    choices=sorted(VARIANTS),
    default="baseline",
    help="Step 16 timing variant. Default: baseline.",
)
parser.add_argument(
    "--gapbs-scale",
    type=int,
    default=16,
    help="Generated graph scale passed as GAPBS -g. Default: 16.",
)
parser.add_argument(
    "--gapbs-trials",
    type=int,
    default=1,
    help="Measured kernel trials passed as GAPBS -n. Default: 1.",
)
parser.add_argument(
    "--gapbs-max-iters",
    type=int,
    default=20,
    help="Maximum kernel iterations or levels passed as GAPBS -i. Default: 20.",
)
parser.add_argument(
    "--gapbs-kernel",
    choices=sorted(KERNEL_SOURCES),
    default="pr_spmv",
    help="Graph kernel to run. Default: pr_spmv.",
)
parser.add_argument(
    "--gapbs-file",
    default="",
    help=(
        "Optional guest-visible GAPBS .sg graph path passed as -f. "
        "The file is still loaded under numactl interleave policy."
    ),
)
parser.add_argument(
    "--cpu-mhz",
    type=float,
    default=2100.0,
    help="CPU frequency. Default: 2100.",
)
parser.add_argument(
    "--num-cores",
    type=int,
    default=1,
    help="Number of KVM/O3 CPU cores exposed to the guest. Default: 1.",
)
parser.add_argument(
    "--omp-threads",
    type=int,
    default=None,
    help="OpenMP thread count for the guest benchmark. Default: --num-cores.",
)
parser.add_argument(
    "--roi-cpu",
    choices=["o3", "timing"],
    default="o3",
    help="Detailed ROI CPU. Final Step 16 numbers should use o3. Default: o3.",
)
parser.add_argument(
    "--fastforward-cpu",
    choices=["kvm", "atomic", "timing"],
    default="kvm",
    help=(
        "CPU used to boot and fast-forward to the ROI. Final Step 16 numbers "
        "should use kvm. Use atomic only on hosts without /dev/kvm access; it "
        "does not change the measured ROI, but boot takes far longer. "
        "Default: kvm."
    ),
)
parser.add_argument(
    "--mmap-noreserve",
    action="store_true",
    help=(
        "Pass MAP_NORESERVE when mapping guest physical memory. Needed on "
        "hosts whose RAM+swap is smaller than the 129GiB guest map, where the "
        "Linux heuristic overcommit policy otherwise refuses the mapping. "
        "Does not change simulated behaviour; only host backing."
    ),
)
parser.add_argument(
    "--prebuilt-benchmark",
    default="",
    help=(
        "Path to a host-built benchmark binary to install into the guest via "
        "the readfile, skipping the in-guest compile. The compile costs ~1s "
        "natively but hours under a detailed CPU, so this is effectively "
        "required for non-KVM runs. Build it statically so it does not depend "
        "on guest libraries: "
        "c++ -O3 -std=c++11 -fopenmp -static -o <out> <kernel>.cc && strip <out>"
    ),
)
parser.add_argument(
    "--small-memory",
    action="store_true",
    help=(
        "Use a 16GiB guest map (node0 8GiB + node1 8GiB) instead of 129GiB, "
        "keeping channel counts, interleaving and DRAM timings identical so "
        "bandwidth/latency behaviour is unchanged. For hosts that cannot "
        "back the full map. Not valid for capacity-sensitive experiments."
    ),
)
parser.add_argument(
    "--checkpoint-save",
    default="",
    help=(
        "Directory to write a checkpoint to once the guest has booted and "
        "after_boot.sh has started, then exit without running the benchmark. "
        "Lets one slow non-KVM boot be amortised across many variant runs."
    ),
)
parser.add_argument(
    "--checkpoint-restore",
    default="",
    help=(
        "Directory of a checkpoint written by --checkpoint-save. Restores "
        "post-boot guest state instead of booting again."
    ),
)
parser.add_argument(
    "--roi-checkpoint-save",
    default="",
    help="Save a checkpoint at the Step 16 ROI-begin hypercall (4) and exit (Step 17 ROI-checkpoint mode).",
)
parser.add_argument(
    "--roi-checkpoint-restore",
    default="",
    help="Restore a --roi-checkpoint-save checkpoint and start the ROI protocol immediately.",
)
parser.add_argument(
    "--max-ticks",
    type=int,
    default=None,
    help="Optional maximum ticks for config-generation smoke validation.",
)
parser.add_argument(
    "--roi-max-insts",
    type=int,
    default=0,
    help=(
        "Optional instruction limit scheduled immediately after the ROI CPU "
        "switch, or after --roi-warmup-insts when warmup is enabled. "
        "A value of 0 disables the measured instruction cap. Default: 0."
    ),
)
parser.add_argument(
    "--roi-warmup-insts",
    type=int,
    default=0,
    help=(
        "Optional unmeasured committed-instruction warmup after switching to "
        "the ROI CPU. Stats are reset again after this limit, then "
        "--roi-max-insts is scheduled if nonzero. Default: 0."
    ),
)
parser.add_argument(
    "--ruby-directory-tbes",
    type=int,
    default=4096,
    help="Ruby transient buffer entries where supported. Default: 4096.",
)
parser.add_argument(
    "--l1i-size",
    default="32KiB",
    help="Private L1I size. Default: 32KiB.",
)
parser.add_argument(
    "--l1i-assoc",
    type=int,
    default=8,
    help="Private L1I associativity. Default: 8.",
)
parser.add_argument(
    "--l1d-size",
    default="48KiB",
    help="Private L1D size. Default: 48KiB.",
)
parser.add_argument(
    "--l1d-assoc",
    type=int,
    default=12,
    help="Private L1D associativity. Default: 12.",
)
parser.add_argument(
    "--l2-size",
    default="2MiB",
    help="Private L2 size. Default: 2MiB.",
)
parser.add_argument(
    "--l2-assoc",
    type=int,
    default=16,
    help="Private L2 associativity. Default: 16.",
)
parser.add_argument(
    "--l3-size",
    default="60MiB",
    help="Shared L3 size. Default: 60MiB.",
)
parser.add_argument(
    "--l3-assoc",
    type=int,
    default=20,
    help="Shared L3 associativity. Default: 20.",
)
parser.add_argument(
    "--num-l3-banks",
    type=int,
    default=1,
    help="Number of shared L3 banks. Default: 1.",
)
parser.add_argument(
    "--cxl-flit-size",
    type=int,
    default=256,
    help="CXL.mem flit size in bytes for the slow-tier link model.",
)
parser.add_argument(
    "--cxl-link-bandwidth",
    default="64GiB/s",
    help="Per-direction CXL.mem link bandwidth.",
)
parser.add_argument(
    "--cxl-base-latency",
    default="60ns",
    help="Per-direction fixed CXL.mem base latency. Default: 60ns.",
)
parser.add_argument(
    "--cxl-queue-depth-flits",
    type=int,
    default=256,
    help="CXL.mem FIFO depth per direction in flits. Default: 256.",
)
args = parser.parse_args()

if args.gapbs_scale <= 0:
    raise ValueError("--gapbs-scale must be positive")
if args.gapbs_trials <= 0:
    raise ValueError("--gapbs-trials must be positive")
if args.gapbs_max_iters <= 0:
    raise ValueError("--gapbs-max-iters must be positive")
if args.cpu_mhz <= 0.0:
    raise ValueError("--cpu-mhz must be positive")
if args.num_cores <= 0:
    raise ValueError("--num-cores must be positive")
if args.omp_threads is not None and args.omp_threads <= 0:
    raise ValueError("--omp-threads must be positive")
if args.ruby_directory_tbes <= 0:
    raise ValueError("--ruby-directory-tbes must be positive")
if args.roi_max_insts < 0:
    raise ValueError("--roi-max-insts must be non-negative")
if args.roi_warmup_insts < 0:
    raise ValueError("--roi-warmup-insts must be non-negative")
if args.l1i_assoc <= 0 or args.l1d_assoc <= 0:
    raise ValueError("L1 associativity values must be positive")
if args.l2_assoc <= 0 or args.l3_assoc <= 0:
    raise ValueError("L2/L3 associativity values must be positive")
if args.num_l3_banks <= 0:
    raise ValueError("--num-l3-banks must be positive")
if args.roi_checkpoint_restore and (args.checkpoint_restore or args.checkpoint_save or args.roi_checkpoint_save):
    raise ValueError("--roi-checkpoint-restore cannot be combined with other checkpoint options")
if args.roi_checkpoint_save and args.checkpoint_save:
    raise ValueError("--roi-checkpoint-save and --checkpoint-save are exclusive")

variant = VARIANTS[args.variant]
if variant["integrity_mac_enable"] and variant["cxl_extra_data_slots"]:
    raise ValueError("integrity MAC and extra CXL data slots must not be combined")
omp_threads = args.omp_threads if args.omp_threads is not None else args.num_cores
effective_l3_size = variant.get("l3_size", args.l3_size)
effective_l3_assoc = variant.get("l3_assoc", args.l3_assoc)
bench_source = (THIS_DIR / KERNEL_SOURCES[args.gapbs_kernel]).read_text()

FASTFORWARD_CPU_TYPES = {
    "kvm": CPUTypes.KVM,
    "atomic": CPUTypes.ATOMIC,
    "timing": CPUTypes.TIMING,
}
fastforward_cpu_type = FASTFORWARD_CPU_TYPES[args.fastforward_cpu]

requires(
    coherence_protocol_required=CoherenceProtocol.MESI_THREE_LEVEL,
    kvm_required=args.fastforward_cpu == "kvm",
)

cache_hierarchy = Step16MESIThreeLevelCacheHierarchy(
    l1i_size=args.l1i_size,
    l1i_assoc=args.l1i_assoc,
    l1d_size=args.l1d_size,
    l1d_assoc=args.l1d_assoc,
    l2_size=args.l2_size,
    l2_assoc=args.l2_assoc,
    l3_size=effective_l3_size,
    l3_assoc=effective_l3_assoc,
    num_l3_banks=args.num_l3_banks,
    ruby_directory_tbes=args.ruby_directory_tbes,
)

memory_cls = SmallTwoTierMemory if args.small_memory else TwoTierMemory
memory = memory_cls(
    cxl_flit_size_bytes=args.cxl_flit_size,
    cxl_link_bandwidth=args.cxl_link_bandwidth,
    cxl_base_latency=args.cxl_base_latency,
    cxl_queue_depth_flits=args.cxl_queue_depth_flits,
    cxl_extra_data_slots=variant["cxl_extra_data_slots"],
    aes_latency=variant["aes_latency"],
    integrity_mac_enable=variant["integrity_mac_enable"],
    mac_store_enable=variant.get("mac_store_enable", False),
    mac_store_bytes=variant.get("mac_store_bytes", 1 << 20),
    tree_enable=variant.get("tree_enable", False),
    tree_ctr_per_line=variant.get("tree_ctr_per_line", 8),
    tree_arity=variant.get("tree_arity", 8),
    tree_cache_bytes=variant.get("tree_cache_bytes", "64KiB"),
    tree_miss_latency=variant.get("tree_miss_latency", "40ns"),
    # Report "Limitation 1" knobs (all off unless the variant sets them).
    **{k: v for k, v in variant.items()
       if k.startswith("inmem_") or k == "mac_store_fetch_bytes"},
)

roi_cpu_type = CPUTypes.O3 if args.roi_cpu == "o3" else CPUTypes.TIMING
processor = SimpleSwitchableProcessor(
    starting_core_type=fastforward_cpu_type,
    switch_core_type=roi_cpu_type,
    isa=ISA.X86,
    num_cores=args.num_cores,
)

if args.fastforward_cpu == "kvm":
    for proc in processor.start:
        proc.core.usePerf = False

board = LargeMemoryX86Board(
    clk_freq=f"{args.cpu_mhz}MHz",
    processor=processor,
    memory=memory,
    cache_hierarchy=cache_hierarchy,
)

if args.mmap_noreserve:
    board.mmap_using_noreserve = True

workload = obtain_resource(
    "x86-ubuntu-24.04-boot-with-systemd", resource_version="5.0.0"
)
workload.set_parameter(
    "disk_image",
    DiskImageResource(local_path=str(NUMACTL_DISK_IMAGE), root_partition="1"),
)

if args.prebuilt_benchmark:
    _bin = Path(args.prebuilt_benchmark).read_bytes()
    _payload = base64.encodebytes(gzip.compress(_bin, 9)).decode().rstrip()
    PREBUILT_BLOCK = f"""
base64 -d <<'STEP16_BIN_EOF' | gzip -d > /tmp/gapbs_kernel_roi
{_payload}
STEP16_BIN_EOF
chmod +x /tmp/gapbs_kernel_roi
echo "prebuilt benchmark installed: $(stat -c %s /tmp/gapbs_kernel_roi) bytes"
"""
else:
    PREBUILT_BLOCK = ""

readfile_contents = f"""#!/bin/bash
set -eux
{PREBUILT_BLOCK}
if [[ -r /proc/sys/kernel/numa_balancing ]]; then
    guest_numa_balancing="$(cat /proc/sys/kernel/numa_balancing)"
    if [[ "$guest_numa_balancing" != "0" ]]; then
        if [[ -w /proc/sys/kernel/numa_balancing ]]; then
            echo 0 > /proc/sys/kernel/numa_balancing
        elif command -v sudo >/dev/null 2>&1; then
            if ! printf '%s\n' 'gem5' | sudo -S -p '' \
                sh -c 'echo 0 > /proc/sys/kernel/numa_balancing'; then
                echo "warning: failed to disable guest NUMA balancing with sudo" >&2
            fi
        else
            echo "warning: cannot disable guest NUMA balancing without write access" >&2
        fi
    fi
    echo "guest_numa_balancing=$(cat /proc/sys/kernel/numa_balancing)"
fi
cat > /tmp/gapbs_roi_common.hh <<'STEP16_COMMON_EOF'
{COMMON_HEADER}
STEP16_COMMON_EOF
cat > /tmp/gapbs_kernel_roi.cc <<'STEP16_CC_EOF'
{bench_source}
STEP16_CC_EOF
cat > /tmp/guest_gapbs_ipc.sh <<'STEP16_SH_EOF'
{GUEST_SCRIPT}
STEP16_SH_EOF
chmod +x /tmp/guest_gapbs_ipc.sh
export GAPBS_SCALE="{args.gapbs_scale}"
export GAPBS_TRIALS="{args.gapbs_trials}"
export GAPBS_MAX_ITERS="{args.gapbs_max_iters}"
export GAPBS_FILE="{args.gapbs_file}"
export GAPBS_KERNEL="{args.gapbs_kernel}"
export OMP_NUM_THREADS="{omp_threads}"
/tmp/guest_gapbs_ipc.sh
"""
workload.set_parameter("readfile_contents", readfile_contents)
if args.checkpoint_restore:
    workload.set_parameter("checkpoint", Path(args.checkpoint_restore))
if args.roi_checkpoint_restore:
    workload.set_parameter("checkpoint", Path(args.roi_checkpoint_restore))
board.set_workload(workload)

point_metadata = {
    "variant": args.variant,
    "gapbs_kernel": args.gapbs_kernel,
    "gapbs_file": args.gapbs_file,
    "gapbs_scale": args.gapbs_scale,
    "gapbs_trials": args.gapbs_trials,
    "gapbs_max_iters": args.gapbs_max_iters,
    "numa_policy": "interleave=0,1",
    "cpu_bind": "node0",
    "roi_cpu": args.roi_cpu,
    "fastforward_cpu": args.fastforward_cpu,
    "small_memory": args.small_memory,
    "roi_max_insts": args.roi_max_insts,
    "roi_warmup_insts": args.roi_warmup_insts,
    "num_cores": args.num_cores,
    "omp_threads": omp_threads,
    "cpu_mhz": args.cpu_mhz,
    "cache_hierarchy": "MESI_Three_Level",
    "l1i_size": args.l1i_size,
    "l1i_assoc": args.l1i_assoc,
    "l1d_size": args.l1d_size,
    "l1d_assoc": args.l1d_assoc,
    "l2_size": args.l2_size,
    "l2_assoc": args.l2_assoc,
    "l3_size": effective_l3_size,
    "l3_assoc": effective_l3_assoc,
    "num_l3_banks": args.num_l3_banks,
    "ruby_directory_tbes": args.ruby_directory_tbes,
    "aes_latency": variant["aes_latency"],
    "integrity_mac_enable": variant["integrity_mac_enable"],
    "cxl_extra_data_slots": variant["cxl_extra_data_slots"],
    "cxl_flit_size": args.cxl_flit_size,
    "cxl_link_bandwidth": args.cxl_link_bandwidth,
    "cxl_base_latency": args.cxl_base_latency,
    "cxl_queue_depth_flits": args.cxl_queue_depth_flits,
    "checkpoint_restore": args.checkpoint_restore,
    "roi_checkpoint_save": args.roi_checkpoint_save,
    "roi_checkpoint_restore": args.roi_checkpoint_restore,
    "config_script": "step_17_section2_baselines/scripts/x86_gapbs_roi_ckpt.py",
}
metadata_path = Path(m5.options.outdir) / "step16_point.json"
metadata_path.write_text(json.dumps(point_metadata, indent=2) + "\n")

warmup_pending = False


class KernelBootedExitHandler(ExitHandler, hypercall_num=1):
    @overrides(ExitHandler)
    def _process(self, simulator: "Simulator") -> None:
        print("First exit: kernel booted under KVM")

    @overrides(ExitHandler)
    def _exit_simulation(self) -> bool:
        return False


class AfterBootStartedExitHandler(AfterBootExitHandler):
    @overrides(AfterBootExitHandler)
    def _process(self, simulator: "Simulator") -> None:
        print("Second exit: after_boot.sh started; staying on KVM for setup")
        if args.checkpoint_save:
            checkpoint_dir = Path(args.checkpoint_save)
            checkpoint_dir.mkdir(parents=True, exist_ok=True)
            print(f"Saving post-boot checkpoint to {checkpoint_dir}")
            simulator.save_checkpoint(checkpoint_dir)
            print("Checkpoint saved; exiting before the benchmark runs")

    @overrides(AfterBootExitHandler)
    def _exit_simulation(self) -> bool:
        return bool(args.checkpoint_save)


def start_roi(simulator: "Simulator") -> None:
    """Body of the Step 16 ROI handler (unchanged), shared by hypercall 4 and the ROI-checkpoint restore."""
    global warmup_pending
    print(f"Switching from KVM to {args.roi_cpu}")
    simulator.switch_processor()
    print("Resetting stats at Step 16 ROI boundary")
    m5.stats.reset()
    if args.roi_warmup_insts:
        warmup_pending = True
        print(
            "Scheduling Step 16 ROI warmup instruction limit: "
            f"{args.roi_warmup_insts}"
        )
        simulator.schedule_max_insts(args.roi_warmup_insts)
    elif args.roi_max_insts:
        print(f"Scheduling Step 16 ROI instruction limit: {args.roi_max_insts}")
        simulator.schedule_max_insts(args.roi_max_insts)


class SwitchAtRoiExitHandler(ExitHandler, hypercall_num=4):
    @overrides(ExitHandler)
    def _process(self, simulator: "Simulator") -> None:
        print("Fourth exit: Step 16 ROI begins")
        if args.roi_checkpoint_save:
            checkpoint_dir = Path(args.roi_checkpoint_save)
            checkpoint_dir.mkdir(parents=True, exist_ok=True)
            print(f"Saving Step 17 ROI checkpoint to {checkpoint_dir}")
            simulator.save_checkpoint(checkpoint_dir)
            print("ROI checkpoint saved; exiting before the ROI CPU switch")
            return
        start_roi(simulator)

    @overrides(ExitHandler)
    def _exit_simulation(self) -> bool:
        return bool(args.roi_checkpoint_save)


class RoiRestoreStartExitHandler(ExitHandler, hypercall_num=6):
    """Scheduled one tick after an ROI-checkpoint restore: start the ROI exactly as hypercall 4 would."""

    @overrides(ExitHandler)
    def _process(self, simulator: "Simulator") -> None:
        print("Restored at Step 16 ROI begin (Step 17 ROI checkpoint)")
        start_roi(simulator)

    @overrides(ExitHandler)
    def _exit_simulation(self) -> bool:
        return False


class DumpAndExitAfterBootScriptExitHandler(ExitHandler, hypercall_num=3):
    @overrides(ExitHandler)
    def _process(self, simulator: "Simulator") -> None:
        print("Third exit: after_boot.sh finished Step 16 script")
        print("Dumping stats after Step 16 ROI")
        m5.stats.dump()

    @overrides(ExitHandler)
    def _exit_simulation(self) -> bool:
        return True


def dump_and_exit_on_max_insts():
    global warmup_pending
    if warmup_pending:
        warmup_pending = False
        print("Step 16 ROI warmup instruction limit reached")
        print("Resetting stats after Step 16 ROI warmup")
        m5.stats.reset()
        if args.roi_max_insts:
            print(f"Scheduling Step 16 measured ROI instruction limit: {args.roi_max_insts}")
            simulator.schedule_max_insts(args.roi_max_insts)
        return False

    print("Step 16 measured ROI instruction limit reached")
    print("Dumping stats after Step 16 measured ROI instruction limit")
    m5.stats.dump()
    return True


simulator = Simulator(
    board=board,
    on_exit_event={ExitEvent.MAX_INSTS: dump_and_exit_on_max_insts},
)
if args.roi_checkpoint_restore:
    simulator._instantiate()  # restores the checkpoint: current tick = checkpoint tick
    simulator.set_hypercall_relative_max_ticks(1, "Step 17 ROI restore start")
if args.max_ticks is None:
    simulator.run()
else:
    simulator.run(max_ticks=args.max_ticks)
