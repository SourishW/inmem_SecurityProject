"""Analytical integrity-tree overhead model for EVALUATION_PLAN.md baselines B4/B5/B6 (NOT a simulation).

Purpose: give bounded estimates of tree-based freshness cost on exactly the system/workloads we simulate in gem5,
until a gem5 IntegrityTreeMemLink (or a USIMM cross-check) exists. Every input is either measured in our gem5
runs or a stated structural parameter of the scheme. Run by make_figures.py; also runnable by hand.

Calibration (per kernel, from measured gem5 points; PR-SPMV values used as fallback when a kernel lacks one):
  CPI_B0, CPI_C          unprotected and encryption-only (B1) CPI
  m  = LLC misses / inst  data accesses reaching memory (protected)
  w  = MAC write reqs / LLC misses from B2 = fraction of misses that also cause a writeback
  eps_ns  = (CPI_C - CPI_B0) / (40 ns * m)      CPI cost of 1 ns added to every miss (MLP-exposed latency)
  c_req   = (CPI_B2 - CPI_C) / (B2 extra reqs/inst)   CPI cost of one extra *overlapped* metadata request
            (B2's hidden MAC request; optimistic: same-address, open-row -> lower bound on per-request cost)

Scheme structure (64 B metadata lines, root on chip, MAC in ECC for all trees = Synergy-style, so no MAC traffic):
  B4 SGX MEE      8 counters/line (56-bit monolithic), 8-ary counter tree
  B5 BMT+split    64 counters/line (64-bit major + 64x6-bit minor), 8-ary hash tree over counter lines
  B6 Morphable    128 counters/line, 128-ary counter tree
Metadata cache: 128 KiB (2048 lines) in total, as in the simulated trees (64 KiB per node).

Recalibrated 2026-12-02 on the simulated trees (IntegrityTreeMemLink; Step 21 runs tree_b4 on BC,
PR, PR-SPMV, STREAM, and tree_b4_m80, tree_b6 on STREAM). What the simulation showed, and the model now uses:
  * A read whose metadata is missing waits about L_miss after its data arrives (39.1 / 40.6 ns for L_miss = 40 ns,
    79.6 ns for 80 ns; 32.9 ns for B6 on STREAM), because all levels are fetched in parallel with the data.
    The earlier optimistic estimate charged no latency at all.
  * eps_ns * (mean stall per read) reproduces the simulated overhead within 1.9 pp on all six points.
  * The earlier per-request cost over-charges metadata traffic, so traffic is now only the upper bound.
  * Reads that miss metadata: BC 71 %, PR 18 %, PR-SPMV 16 %, STREAM B4 14 % (the earlier uniform model: 98 % on
    GAPBS). Upper levels are NOT always cached. The miss rate does not transfer between kernels: BC's curve applied
    to PR / PR-SPMV, before they were simulated, predicted 38.8-41.8 / 42.2-45.6 % against 27.0 / 29.6 % simulated.
Model:
  lo: dCPI = eps_ns * L_miss * r         r = fraction of reads that need a metadata fetch
  hi: dCPI = eps_ns * L_miss * r_hi + c_req * x,   x = m (1 + w) * sum_i f_i * (1 + wb)
  L_miss = 40 ns is an INPUT of both the model and the simulator (pad generation after the counter arrives), so
  it is not validated by the comparison. Sensitivity: the simulated tree_b4_m80 point.
Where r and f_i come from (eps_ns and c_req never use a tree run):
  STREAM (estimate_stream): structural, one counter-line miss per ctr consecutive lines; no tree run used.
  GAPBS: fetches per access vs bytes covered by one node, f(G), measured in tree_b4 on the SAME kernel, log-log
    interpolated to each scheme's level coverage. B4: r = measured value. B5/B6: r_hi = f(G) scaled by r/f_0 of tree_b4
    (over-predicts: same cache, fewer competing lines), r (lo) = footprint-fit value below (under-predicts).
    So the GAPBS B4 bars are in-sample for the miss rate (only eps, i.e. the latency rule, is tested); B5/B6 on
    GAPBS are extrapolated from B4; B6 was simulated afterwards (tree_b6) and is compared in the README, not fitted.
  wb = metadata writebacks per metadata fetch, measured in the same run (STREAM: tree_b4; GAPBS: tree_b4, same kernel).
Capacity sweep (C2): uniform access, footprint = 25 % of capacity; p and E as below.
  N_0 = F / (64 * ctr_per_line) counter lines touched; N_i = ceil(N_{i-1} / arity), up to depth(Cap);
  cached top-down; p = miss probability of the counter line; E = expected uncached tree levels per miss.
  lo / hi as above with r = p, x = m p (1 + E)(1 + w)(1 + wb).
  serial: hi + eps_ns * L_mem * p * E  = every uncached tree level fetched one after another (not simulated).
overhead = (CPI_C + dCPI) / CPI_B0 - 1
L_mem = 210 ns: mean of local (~150 ns) and CXL (~270 ns) unloaded latency from the InMem report's Fig 3.
Default footprint for the scale-16 GAPBS kernels: 6 MiB (PROJECT_STATE.md: "~6MB working set").

B8 Toleo (Dong et al., arXiv 2410.12749; parameters from its Table 3 / Sec. 4-7), same calibration, no tree:
  data + MAC (+ upper version) in conventional memory, MAC cached on chip (32 KB/core); 27-bit stealth versions
  on a trusted device behind CXL IDE (95 ns link, HMC 15 ns). On an LLC miss the version caches (256-entry L2-TLB
  extension, 12 B flat entry per 4 KiB page; 28 KB overflow buffer, ignored) are probed in parallel with the data
  access. Version miss prob. p = 1 - min(1, 256 / pages touched) (uniform access, like the trees; the paper
  reports 98 % hits on its workloads, so this p is pessimistic for scale-16 GAPBS).
  version requests / inst  x = m * p * (1 + w)      (READ on misses, UPDATE on writebacks)
  lo: base = C (MAC always cached, as Toleo's MAC cache intends);       dCPI = c_req * x
      (= the case where 95 ns is the round trip, so the version never arrives after local data)
  hi: base = B2 (every MAC fetched; measured B2 when this kernel has it); dCPI = c_req * x
      + eps_ns * p * mean_tier( max(0, L_toleo - L_tier) ),  L_toleo = 2*95 + 15 ns, L_tier in {150, 270} ns
      (version needed for the decryption pad: exposed only when it returns after the data)

B9 ShieldCXL (Choi et al., ACM TACO 22(1) 2025; baselines/papers/B9_shieldcxl_taco25.pdf), same calibration:
  CXL-only memory (no local DDR) in a FIPS 140-3 sealed device; whole flits (header too) encrypted with CXL IDE
  AES-GCM, skid mode; data encrypted at the CPU (= our C), data MAC stored and checked inside the device (no link
  MAC traffic, no tree). Applied to our system (pages interleaved 50/50 local/CXL), moving the local half behind
  the CXL link adds our model's CXL round trip (2 x 60 ns) to half the misses: +60 ns average per miss.
  Dummy flits ("flexible dummy", paper Sec. 6.4 / Fig 12): performance factor d = 0.980 / 0.959 / 0.960 of
  no-dummy for LLC MPKI < 10 / < 40 / >= 40.
  Without DRAM cache:  lo = All-Lazy (skid) authentication, device MAC free (cached in its 16 KB MAC cache):
                            CPI = (CPI_C + eps_ns * 60) / d
                       hi = verify-before-use ("Strict CPU", 0.925 of All Lazy, paper Sec. 6.6) and every
                            device MAC an extra DRAM access: CPI = (CPI_C + eps_ns*60 + c_req*m*(1+w)) / d / 0.925
  With 256 MB in-package HBM cache (paper default; extra on-package hardware the other schemes do not get):
       hit h = min(1, 256 MiB / footprint) (uniform access), CXL penalty on misses only: eps_ns * 60 * (1 - h) ...
       lo as above with that penalty; hi additionally / 0.955 (Strict CPU with HBM cache) instead of / 0.925.
  Sanity check against the paper: Fig 10, no cache, high-MPKI ShieldCXL ~0.6-0.7x unsecure DDR (40-65 % ovh).
  The CXL latency used is OUR system's (120 ns RTT), not the paper's 80 ns port delay, so all bars share one system.
"""
import csv, json, math, os, re
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]  # repo root
FIG = Path(os.environ.get("S17_FIG", REPO / "artifacts/figures/section2_baselines"))  # Step 21 overrides
OLD_CSV = Path(os.environ.get("S17_OLD_CSV", REPO / "artifacts/figures/gapbs_interleave_ipc/gapbs_ipc_results.csv"))
NEW_CSV = Path(os.environ.get("S17_NEW_CSV", REPO / "step_17_section2_baselines/artifacts/parsed/gapbs_ipc_results.csv"))

SCHEMES = {  # name: (counters per 64 B line, tree arity)
    "B4_sgx_mee": (8, 8),
    "B5_split64": (64, 8),
    "B6_morphable": (128, 128),
}
CACHE_LINES = 128 * 1024 // 64
L_MEM_NS = 210.0
FOOTPRINT = 6 * 2**20
CAP_SIM = 16 * 2**30   # --small-memory guest (protected capacity in the simulated system)
L_MISS_NS = 40.0       # tree_miss_latency of tree_b4 / tree_b6
RUNS = Path(os.environ.get("S17_TREE_RUNS", REPO / "step_21_eval_rerun/artifacts/runs"))


def rows():
    out = {}
    for p in (OLD_CSV, NEW_CSV):  # new supersedes old
        if p.exists():
            for r in csv.DictReader(open(p)):
                out[(r["gapbs_kernel"], r["variant"])] = r
    return out


def calib(data, k):
    # B0 and C MUST be the same kernel (mixing kernels gave negative estimates once). Only the per-request cost
    # (c_req, w from B2 vs C) may fall back to PR-SPMV, and then it is computed entirely within PR-SPMV.
    b0, c = data.get((k, "baseline")), data.get((k, "aes"))
    if not (b0 and c):
        return None
    ref = k if (k, "aes_mac") in data else "pr_spmv"
    b2, c_ref = data.get((ref, "aes_mac")), data.get((ref, "aes"))
    if not (b2 and c_ref):
        return None
    cpi = lambda r: 1 / float(r["ipc"])
    m = float(c["llc_misses"]) / float(c["sim_insts"])
    reqs = (float(b2["integrity_mac_read_reqs"]) + float(b2["integrity_mac_write_reqs"])) / float(b2["sim_insts"])
    return dict(cpi_b0=cpi(b0), cpi_c=cpi(c), m=m,
                w=float(b2["integrity_mac_write_reqs"]) / max(1.0, float(b2["integrity_mac_read_reqs"])),
                eps_ns=(cpi(c) - cpi(b0)) / 40.0,                  # dCPI per ns added to every miss
                c_req=(cpi(b2) - cpi(c_ref)) / reqs,
                sources={"baseline": b0.get("run_dir", ""), "aes": c.get("run_dir", ""),
                         "aes_mac": b2.get("run_dir", "")},
                cpi_b2_own=cpi(b2) if ref == k else None,
                fallback=[] if ref == k else ["aes_mac (c_req, w from pr_spmv)"])


def walk(ctr_per_line, arity, footprint, capacity):
    """Return (p, E, depth): counter-line miss prob, expected uncached tree levels per miss, tree depth."""
    depth = max(1, math.ceil(math.log(capacity / (64 * ctr_per_line), arity)))
    sizes = [max(1, math.ceil(footprint / (64 * ctr_per_line)))]
    for _ in range(depth - 1):
        sizes.append(max(1, math.ceil(sizes[-1] / arity)))
    free = CACHE_LINES
    hit = [0.0] * len(sizes)
    for i in reversed(range(len(sizes))):           # hottest (top) levels first
        take = min(free, sizes[i]); hit[i] = take / sizes[i]; free -= take
    p = 1 - hit[0]
    e, reach = 0.0, 1.0                              # walk upward until the first cached level
    for i in range(1, len(sizes)):
        reach *= (1 - hit[i - 1]) if i > 1 else 1.0
        e += reach * (1 - hit[i])
    return p, e, depth


def sim_point(kernel, variant):
    """Metadata behaviour of one simulated point, summed over both nodes; None if it has not been run."""
    d = RUNS / f"{variant}_{kernel}"
    if not (d / "stats.txt").exists() or (d / "status.txt").read_text().strip() != "0":
        return None
    s = {}
    for line in open(d / "stats.txt", errors="replace"):
        a = line.split()
        if len(a) >= 2:
            try:
                s[a[0]] = float(a[1])
            except ValueError:
                pass
    out = dict(cpi=1 / s["board.processor.switch.core.ipc"])
    tot = lambda key: sum(v for k, v in s.items() if re.fullmatch(rf"board\.memory\.node[01]_tree\.{key}", k))
    acc = tot("reads") + tot("writes")
    if acc:
        fetch = tot(r"fetchesPerLevel::\d+")
        f = [tot(f"fetchesPerLevel::{i}") / acc for i in range(9)]
        while f and f[-1] == 0:
            f.pop()
        out.update(r=tot("missPenaltyReads") / tot("reads"), f=f, wb=tot("metaWritebacks") / fetch,
                   cxl_reads=s["board.memory.node1_tree.reads"] / tot("reads"),
                   cxl_stall=s["board.memory.node1_tree.readVerifyStallTicks"] / tot("readVerifyStallTicks"),
                   stall_ns=tot("readVerifyStallTicks") / 1000 / tot("reads"),
                   x=(fetch + tot("metaWritebacks")) / s["board.processor.switch.core.commitStats0.numInsts"])
    return out


def curve(f, g, ctr=8, arity=8):
    """Fetches per access at node coverage g bytes: log-log interpolation of tree_b4's per-level fetches."""
    pts = [(math.log(64 * ctr * arity**i), math.log(v)) for i, v in enumerate(f)]
    lg = math.log(g)
    if lg >= pts[-1][0]:
        return math.exp(pts[-1][1])
    for (x0, y0), (x1, y1) in zip(pts, pts[1:]):
        if lg <= x1:
            return math.exp(y0 + (y1 - y0) * (lg - x0) / (x1 - x0))


def overheads(cal, r_lo, r_hi, x, l_miss=L_MISS_NS):
    ov = lambda d: ((cal["cpi_c"] + d) / cal["cpi_b0"] - 1) * 100
    lo = cal["eps_ns"] * l_miss * r_lo
    return ov(lo), ov(cal["eps_ns"] * l_miss * r_hi + cal["c_req"] * x)


def estimate_kernel(cal, sim, ctr, arity, footprint, capacity):
    """GAPBS: metadata-fetch curve measured in this kernel's simulated tree_b4."""
    p, _, depth = walk(ctr, arity, footprint, capacity)
    levels = [curve(sim["f"], 64 * ctr * arity**i) for i in range(depth)]
    r_hi = sim["r"] * levels[0] / sim["f"][0]
    r_lo = r_hi if (ctr, arity) == (8, 8) else min(p, r_hi)
    x = cal["m"] * (1 + cal["w"]) * sum(levels) * (1 + sim["wb"])
    lo, hi = overheads(cal, r_lo, r_hi, x)
    return lo, hi, dict(r_lo=r_lo, r_hi=r_hi, fetches_per_access=levels, extra_per_inst=x)


def estimate_stream(cal, wb, f, l_miss=L_MISS_NS):
    """Streaming: f = structural fetches per access, per level (step_19 make_figures.py tree_levels)."""
    x = cal["m"] * (1 + cal["w"]) * sum(f) * (1 + wb)
    return overheads(cal, f[0], f[0], x, l_miss)


def estimate(cal, wb, ctr, arity, footprint, capacity):
    """Uniform access (capacity sweep)."""
    p, e, depth = walk(ctr, arity, footprint, capacity)
    x = cal["m"] * p * (1 + e) * (1 + cal["w"]) * (1 + wb)
    lo, hi = overheads(cal, p, p, x)
    serial = hi + cal["eps_ns"] * L_MEM_NS * p * e / cal["cpi_b0"] * 100
    return lo, hi, dict(p=p, E=e, depth=depth, extra_per_inst=x, serial=serial)


TOLEO_TLB_ENTRIES = 256
TOLEO_LAT_NS = 2 * 95.0 + 15.0
TIER_LAT_NS = (150.0, 270.0)


def estimate_toleo(cal, footprint):
    pages = max(1, math.ceil(footprint / 4096))
    p = 1 - min(1.0, TOLEO_TLB_ENTRIES / pages)
    x = cal["m"] * p * (1 + cal["w"])
    traffic = cal["c_req"] * x
    exposed = sum(max(0.0, TOLEO_LAT_NS - t) for t in TIER_LAT_NS) / len(TIER_LAT_NS)
    cpi_b2 = cal["cpi_b2_own"] or (cal["cpi_c"] + cal["c_req"] * cal["m"] * (1 + cal["w"]))
    ov = lambda base, d: ((base + d) / cal["cpi_b0"] - 1) * 100
    lo = ov(cal["cpi_c"], traffic)
    hi = ov(cpi_b2, traffic + cal["eps_ns"] * p * exposed)
    return lo, hi, dict(p=p, pages=pages, extra_per_inst=x, exposed_ns=exposed,
                        b2_base="measured" if cal["cpi_b2_own"] else "modelled (m*(1+w) MAC reqs)")


SHIELD_CXL_EXTRA_NS = 0.5 * 2 * 60.0   # local half of the pages moved behind the CXL link (our model's RTT)
SHIELD_HBM_BYTES = 256 * 2**20


def estimate_shieldcxl(cal, footprint, hbm_cache):
    mpki = cal["m"] * 1000
    d = 0.980 if mpki < 10 else (0.959 if mpki < 40 else 0.960)
    h = min(1.0, SHIELD_HBM_BYTES / footprint) if hbm_cache else 0.0
    lat = cal["eps_ns"] * SHIELD_CXL_EXTRA_NS * (1 - h)
    mac = cal["c_req"] * cal["m"] * (1 + cal["w"])
    strict = 0.955 if hbm_cache else 0.925
    ov = lambda cpi: (cpi / cal["cpi_b0"] - 1) * 100
    lo = ov((cal["cpi_c"] + lat) / d)
    hi = ov((cal["cpi_c"] + lat + mac) / d / strict)
    return lo, hi, dict(mpki=mpki, dummy_factor=d, hbm_hit=h, cxl_extra_ns_per_miss=SHIELD_CXL_EXTRA_NS * (1 - h),
                        strict_cpu_factor=strict)


LFL_KERNELS = [("bc", "BC"), ("pr", "PR"), ("pr_spmv", "PR-SPMV"), ("stream", "STREAM")]


def like_for_like():
    """Trees with the 10 ns MAC check InMem pays. B4 and Morphable-shaped B6, all four workloads.

    Simulated: the tree without a check (T), and with a 10 ns check on every read (tree_*_mac, charged as in B3).
    Estimated (nothing run): the tree on CXL only with checks on CXL reads only, InMem's scope:
        same scope = C + q * (tree - C) + s * (tree_mac - tree)
        s = fraction of tree-protected reads that are CXL; q = CXL share of the simulated metadata stall.
    Assumes one ns costs the same on local and CXL reads and the parts add. Not adjusted: on-chip storage, Morphable
    counter overflow (not modelled), pads.
    """
    rows_out = []
    trees = (("tree_b4", "B4"), ("tree_b6", "B6"))
    for k, label in LFL_KERNELS:
        g = {v: sim_point(k, v) for v in ("baseline", "aes", "inmem_cost", "inmem_cost_mac256k",
                                          "tree_b4", "tree_b4_mac", "tree_b6", "tree_b6_mac")}
        if not all(g.values()):
            print("like_for_like: missing", k, [v for v in g if not g[v]]); continue
        b0 = g["baseline"]["cpi"]
        ov = lambda v: (g[v]["cpi"] / b0 - 1) * 100
        c = ov("aes")
        for t, name in trees:
            s, q = g[t]["cxl_reads"], g[t]["cxl_stall"]
            d, check = ov(t) - c, ov(t + "_mac") - ov(t)
            rows_out.append(dict(kernel=label, tree=name, enc_only=c, inmem_llc=ov("inmem_cost"),
                                 inmem_256k=ov("inmem_cost_mac256k"), tree_sim=ov(t), tree_check_all=ov(t + "_mac"),
                                 tree_same_scope=c + q * d + s * check, check_pp=check,
                                 reads_missing_metadata=g[t]["r"], cxl_read_frac=s, cxl_stall_frac=q))
    if not rows_out:
        return
    num = ("enc_only", "inmem_llc", "inmem_256k", "tree_sim", "tree_check_all", "tree_same_scope")
    for _, name in trees:
        rs = [r for r in rows_out if r["tree"] == name and r["kernel"] != "GeoMean"]
        rows_out.append(dict(kernel="GeoMean", tree=name, **{
            n: (math.prod(1 + r[n] / 100 for r in rs) ** (1 / len(rs)) - 1) * 100 for n in num}))
    rows_out.sort(key=lambda r: r["tree"])
    with open(FIG / "like_for_like_trees.csv", "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(rows_out[0]))
        w.writeheader(); w.writerows(rows_out)
    cols = [("inmem_llc", "InMem, MAC in LLC"), ("inmem_256k", "InMem, 256 KiB store"), ("tree_sim", "Tree, no check"),
            ("tree_check_all", "Tree + check, all reads"), ("tree_same_scope", "CXL-only tree + check (est.)")]
    md = ["| Kernel | Tree | " + " | ".join(l for _, l in cols) + " |", "|---|---|" + "---|" * len(cols)]
    md += [f"| {r['kernel']} | {r['tree']} | " + " | ".join(f"{r[k]:.1f} %" for k, _ in cols) + " |" for r in rows_out]
    (FIG / "like_for_like_trees.md").write_text("\n".join(md) + "\n")

    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    show = [("B4", "inmem_llc", "InMem, MAC in LLC", "#7A1F5C", ""),
            ("B4", "inmem_256k", "InMem, 256 KiB store", "#2E6B3A", ""),
            ("B4", "tree_sim", "SGX-style tree (B4), no MAC check", "#5E4B36", ""),
            ("B4", "tree_check_all", "SGX-style tree (B4) + 10 ns check, all reads", "#A08A6E", ""),
            ("B4", "tree_same_scope", "B4 on CXL only + check on CXL reads (estimate)", "#E5C9A8", "///"),
            ("B6", "tree_sim", "Morphable-shaped (B6), no MAC check", "#4B3F8F", ""),
            ("B6", "tree_check_all", "Morphable-shaped (B6) + 10 ns check, all reads", "#9A8FD1", ""),
            ("B6", "tree_same_scope", "B6 on CXL only + check on CXL reads (estimate)", "#DAD5F2", "///")]
    by = {(r["kernel"], r["tree"]): r for r in rows_out}
    names = [l for _, l in LFL_KERNELS if (l, "B4") in by] + ["GeoMean"]
    fig, ax = plt.subplots(figsize=(13, 4.8))
    w = 0.108
    for i, (t, key, lab, col, hat) in enumerate(show):
        for j, n in enumerate(names):
            x, v = j + (i - 3.5) * w, by[(n, t)][key]
            ax.bar(x, v, w - 0.008, color=col, hatch=hat, edgecolor="#333" if hat else "white", linewidth=0.5,
                   label=lab if j == 0 else None)
            ax.text(x, v + 0.4, f"{v:.1f}", ha="center", fontsize=6.4, color="#333")
    ax.set_xticks(range(len(names)), names)
    ax.set_ylabel("Overhead vs unprotected (%)")
    ax.spines[["top", "right"]].set_visible(False)
    ax.yaxis.grid(True, lw=0.4, alpha=0.6); ax.set_axisbelow(True)
    ax.legend(fontsize=7, frameon=False, loc="lower left", bbox_to_anchor=(0, 1.01), ncol=3)
    fig.text(0.01, 0.005, "Solid = simulated. Hatched = estimate (tree_model.py like_for_like). Trees protect local + CXL memory except "
             "where hatched. On-chip storage not equalised; B6 without counter overflow.", fontsize=6, color="#444")
    fig.tight_layout(rect=(0, 0.03, 1, 1))
    for e in ("pdf", "png"):
        fig.savefig(FIG / f"like_for_like_trees.{e}", dpi=150)
    plt.close(fig)


def main():
    FIG.mkdir(parents=True, exist_ok=True)
    data = rows()
    est, notes = {}, {}
    for k in ("bc", "pr", "pr_spmv"):
        if (k, "baseline") not in data:
            continue  # only estimate kernels we have measured at least the baseline for
        cal, sim = calib(data, k), sim_point(k, "tree_b4")
        if not (cal and sim):
            continue
        est[k], notes[k] = {}, {"calibration": cal}
        for s, (ctr, ar) in SCHEMES.items():
            lo, hi, d = estimate_kernel(cal, sim, ctr, ar, FOOTPRINT, CAP_SIM)
            est[k][s] = [round(lo, 2), round(hi, 2)]
            notes[k][s] = d
        lo, hi, d = estimate_toleo(cal, FOOTPRINT)
        est[k]["B8_toleo"] = [round(lo, 2), round(hi, 2)]
        notes[k]["B8_toleo"] = d
        for name, hbm in (("B9_shieldcxl", False), ("B9_shieldcxl_hbm", True)):
            lo, hi, d = estimate_shieldcxl(cal, FOOTPRINT, hbm)
            est[k][name] = [round(lo, 2), round(hi, 2)]
            notes[k][name] = d
    (FIG / "tree_estimates.json").write_text(json.dumps(est, indent=1))
    (FIG / "tree_estimates_details.json").write_text(json.dumps(notes, indent=1, default=str))
    sim = sim_point("pr_spmv", "tree_b4")
    if sim:
        scaling(data, sim)
    like_for_like()


def scaling(data, sim):
    """Claim C2 plot: overhead vs protected capacity, footprint = 25% of capacity (large-memory use), PR-SPMV calib."""
    cal = calib(data, "pr_spmv")
    if not cal:
        return
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    caps = [2**k for k in range(34, 43)]   # 16 GiB .. 4 TiB
    fig, ax = plt.subplots(figsize=(8.6, 3.4))
    colors = {"B4_sgx_mee": "#937860", "B5_split64": "#DA8BC3", "B6_morphable": "#8172B3"}
    labels = {"B4_sgx_mee": "SGX MEE tree (B4)", "B5_split64": "BMT + split ctrs (B5)", "B6_morphable": "Morphable (B6)"}
    rows_out = []
    for s, (ctr, ar) in SCHEMES.items():
        lo, hi, ser = [], [], []
        for c in caps:
            l, h, d = estimate(cal, sim["wb"], ctr, ar, c / 4, c)
            lo.append(l); hi.append(h); ser.append(d["serial"])
            rows_out.append((s, c, l, h, d["depth"], d["p"], d["E"], d["serial"]))
        xs = [c / 2**30 for c in caps]
        ax.fill_between(xs, lo, hi, color=colors[s], alpha=0.25)
        ax.plot(xs, lo, color=colors[s], lw=1.2, label=f"{labels[s]} (lo–hi band)")
        ax.plot(xs, hi, color=colors[s], lw=1.2, ls="--")
        ax.plot(xs, ser, color=colors[s], lw=0.9, ls=":", label=f"{s[:2]}, serial walk (not simulated)")
    # B4 if every capacity kept PR-SPMV's simulated metadata miss rate (optimistic: that run is 16 GiB, scale 16)
    loc = [estimate_kernel(cal, sim, 8, 8, FOOTPRINT, c)[1] for c in caps]
    ax.plot([c / 2**30 for c in caps], loc, color=colors["B4_sgx_mee"], lw=1.4, ls="-.",
            label="B4, PR-SPMV's simulated locality (hi)")
    rows_out += [("B4_simulated_locality", c, estimate_kernel(cal, sim, 8, 8, FOOTPRINT, c)[0], h, "", sim["r"], "", "")
                 for c, h in zip(caps, loc)]
    lo, hi = [], []
    for c in caps:
        l, h, d = estimate_toleo(cal, c / 4)
        lo.append(l); hi.append(h); rows_out.append(("B8_toleo", c, l, h, 0, d["p"], 0, ""))
    xs = [c / 2**30 for c in caps]
    ax.fill_between(xs, lo, hi, color="#CCB974", alpha=0.3)
    ax.plot(xs, lo, color="#A08A2A", lw=1.2, label="Toleo (B8) (lo–hi band)")
    ax.plot(xs, hi, color="#A08A2A", lw=1.2, ls="--")
    for name, hbm, col, lab in (("B9_shieldcxl", False, "#C0392B", "ShieldCXL (B9), no DRAM cache"),
                                ("B9_shieldcxl_hbm", True, "#E67E22", "ShieldCXL (B9) + 256 MB HBM cache")):
        lo, hi = [], []
        for c in caps:
            l, h, d = estimate_shieldcxl(cal, c / 4, hbm)
            lo.append(l); hi.append(h); rows_out.append((name, c, l, h, 0, d["hbm_hit"], 0, ""))
        ax.fill_between(xs, lo, hi, color=col, alpha=0.2)
        ax.plot(xs, lo, color=col, lw=1.2, label=f"{lab} (lo–hi band)")
        ax.plot(xs, hi, color=col, lw=1.2, ls="--")
    cpi = lambda v: 1 / float(data[("pr_spmv", v)]["ipc"])
    for v, lab, col, lw, ls in (("inmem", "InMem (measured; no capacity dependence)", "#55A868", 3.0, "-"),
                                ("aes", "C (measured)", "#4C72B0", 1.0, ":")):
        if ("pr_spmv", v) in data:
            ax.axhline((cpi(v) / cpi("baseline") - 1) * 100, color=col, lw=lw, ls=ls, label=lab)
    ax.set_xscale("log", base=2)
    ax.set_xticks([16, 64, 256, 1024, 4096], ["16 GiB", "64 GiB", "256 GiB", "1 TiB", "4 TiB"])
    ax.set_xlabel("Protected capacity (footprint = 25% of capacity)")
    ax.set_ylabel("Overhead vs unprotected (%)")
    ax.set_yscale("log"); ax.yaxis.grid(True, which="both", lw=0.3, alpha=0.5)
    from matplotlib.ticker import FixedLocator, NullFormatter
    ax.yaxis.set_major_locator(FixedLocator([20, 30, 50, 100, 200, 500, 1000]))
    ax.set_yticklabels(["20", "30", "50", "100", "200", "500", "1000"]); ax.yaxis.set_minor_formatter(NullFormatter())
    ax.set_ylim(20, None)
    ax.legend(fontsize=6, loc="upper left", bbox_to_anchor=(1.01, 1), frameon=False)  # outside: never hides curves
    fig.text(0.01, 0.005, "ANALYTICAL model calibrated on measured PR-SPMV gem5 points (scale 16, 1 core); "
             "trees: read stall from simulated B4/B6, uniform-random access; 128 KiB metadata cache; capacities not simulated.", fontsize=5.3, color="#444")
    fig.tight_layout(rect=(0, 0.03, 1, 1))
    fig.savefig(FIG / "figC2_tree_capacity_scaling_model.pdf"); plt.close(fig)
    with open(FIG / "tree_capacity_scaling_model.csv", "w", newline="") as f:
        w = csv.writer(f); w.writerow(["scheme", "capacity_bytes", "overhead_lo_pct", "overhead_hi_pct",
                                       "tree_depth", "ctr_miss_prob", "uncached_levels_per_miss", "overhead_serial_walk_pct"])
        w.writerows(rows_out)


if __name__ == "__main__":
    main()
