"""ANALYTICAL stand-in for the InMem report's Fig 3 (loaded latency vs injected read bandwidth). NOT a simulation.

Why a model: Fig 3 comes from Step 12, which requires /dev/kvm (unavailable to this account; see README.md).
Replace this figure with the Step 12 sweep (step_12_bw_latency_curve/scripts/run_dma_bwlat_parallel.sh) once
KVM access exists.

Model (one bottleneck per variant, M/D/1 queueing in front of it, read-only injection like Step 12):
  capacity  = min( DRAM_eff / dram_ops_per_access ,  link_bw * 64 B / link_bytes_per_read )   [GiB/s of data]
  latency   = L0 + rho / (2 (1 - rho)) * service,  service = 64 B / capacity,  rho = load / capacity
Parameters (AGENTS.md / report Table 2 unless noted):
  CXL link 64 GiB/s per direction, 256 B flits of 16 B slots, 60 ns base latency per direction (+120 ns RTT)
  S2M read response with 64 B data ~ 4.5 slots (4 data + shared header slot) = 72 B; InMem adds one 16 B slot
  CXL backing DRAM: 2 logical DDR5-4400 channels, ~52 GB/s achievable (AGENTS.md Step 12 target)
  Local DRAM: 8 logical channels, ~218 GB/s achievable (AGENTS.md)
  L0 local = 150 ns (read off report Fig 3, approximate); AES +40 ns; B3 +10 ns verify; CXL +120 ns
  B2 (C+I): one extra hidden MAC request per access -> 2 DRAM operations/access, +~1.5 slots on the link
  InMem / B7 SecDDR: MAC in ECC bits -> 1 DRAM op; reads carry one MAC either way, so B7 == InMem for this
  read-only test (they differ on writes: InMem sends 2 MACs, SecDDR 1)
Only the knee location (capacity) is meaningful; the curve shape is plain M/D/1 and therefore sharper than
a real DRAM/link queue. Trees (B4-B6) are omitted: their DMA-stream metadata locality is not modelled here.
"""
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]  # repo root
OUT = REPO / "artifacts/figures/section2_baselines/fig3_bw_latency_model.pdf"

GIB = 2**30
DRAM_CXL = 52e9 / GIB          # GiB/s achievable
DRAM_LOCAL = 218e9 / GIB
LINK = 64.0                    # GiB/s per direction
SLOT = 16
READ_BYTES = 4.5 * SLOT        # 72 B per 64 B read response
L0_LOCAL, AES, B3_VERIFY, CXL_RTT = 150.0, 40.0, 10.0, 120.0

VARIANTS = [  # label, L0 ns, DRAM ops/access, link bytes per 64B read (None = local, no link), colour, style
    ("Local", L0_LOCAL, 1, None, "#1f77b4", "-"),
    ("Local(C)", L0_LOCAL + AES, 1, None, "#2ca02c", "-"),
    ("CXL", L0_LOCAL + CXL_RTT, 1, READ_BYTES, "#ff7f0e", "-"),
    ("CXL(C) = B1", L0_LOCAL + CXL_RTT + AES, 1, READ_BYTES, "#9467bd", "-"),
    ("CXL(C+I, MAC in ECC, +10 ns) = B3", L0_LOCAL + CXL_RTT + AES + B3_VERIFY, 1, READ_BYTES, "#7f7f7f", "--"),
    ("CXL(C+I, separate MAC) = B2", L0_LOCAL + CXL_RTT + AES, 2, READ_BYTES + 1.5 * SLOT, "#8c564b", "-"),
    ("InMem (= SecDDR/B7 for reads)", L0_LOCAL + CXL_RTT + AES, 1, READ_BYTES + SLOT, "#d62728", "-"),
]


def curve(l0, dram_ops, link_bytes, local):
    cap = (DRAM_LOCAL if local else DRAM_CXL) / dram_ops
    if not local:
        cap = min(cap, LINK * 64 / link_bytes)
    service = 64 / (cap * GIB) * 1e9  # ns per 64 B at the bottleneck
    xs, ys = [], []
    load = 0.5
    while load < 300:
        rho = load / cap
        if rho >= 0.995:
            xs.append(load); ys.append(1250); break
        xs.append(load); ys.append(min(1250, l0 + rho / (2 * (1 - rho)) * service))  # plain M/D/1 wait
        load *= 1.05
    return xs, ys, cap


def main():
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    fig, ax = plt.subplots(figsize=(6.2, 3.4))
    caps = []
    for lab, l0, ops, lb, col, ls in VARIANTS:
        xs, ys, cap = curve(l0, ops, lb, lb is None)
        caps.append((lab, cap))
        ax.plot(xs, ys, color=col, ls=ls, lw=1.4, marker="o", ms=2.2, label=f"{lab} (knee≈{cap:.0f} GiB/s)")
    ax.set_xscale("log", base=2)
    ax.set_xticks([1, 2, 4, 8, 16, 32, 64, 128, 256], ["1", "2", "4", "8", "16", "32", "64", "128", "256"])
    ax.set_xlim(0.5, 300); ax.set_ylim(0, 1300)
    ax.set_xlabel("Injected Load (GiB/s)"); ax.set_ylabel("Latency (ns)")
    ax.set_title("Bandwidth vs Latency — ANALYTICAL MODEL (not simulated; Step 12 needs KVM)", fontsize=8)
    ax.grid(True, lw=0.3, alpha=0.5); ax.legend(fontsize=5.6, loc="upper left")
    fig.tight_layout(); fig.savefig(OUT); plt.close(fig)
    (OUT.with_suffix(".csv")).write_text("variant,saturation_GiBps\n" + "".join(f"{l},{c:.2f}\n" for l, c in caps))


if __name__ == "__main__":
    main()
