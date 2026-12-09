#!/usr/bin/env python3
"""Step 19 figures: STREAM under a finite MAC_old store (MODELING_PLAN.md L2).

Reads every finished point in step_19_mac_store/artifacts/runs (status 0 + switch-core stats) and writes to
artifacts/figures/mac_store/:
  stream_macstore.pdf / .png   (a) IPC overhead per variant vs unprotected baseline (or IPC relative to inmem
                                   until baseline exists); (b) MAC_old fetches per 1000 instructions
  stream_macstore.csv / .md     every metric per point (table view)
Overhead definition as in the report: (IPC_baseline / IPC_variant - 1) x 100.
Safe to run at any time; points still running are listed as pending.
Run:  tools/venv/bin/python step_19_mac_store/scripts/make_figures.py
"""
import csv
import importlib.util
import json
import math
import os
import re
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]  # repo root
S = REPO / "step_19_mac_store"
RUNS = Path(os.environ.get("S19_RUNS", S / "artifacts" / "runs"))  # Step 21 overrides
QUEUE = Path(os.environ.get("S19_QUEUE", S / "scripts" / "queue.txt"))
OUT = Path(os.environ.get("S19_OUT", REPO / "artifacts" / "figures" / "mac_store"))
SUFFIX = os.environ.get("S19_SUFFIX", "_stream_g16_n1")
os.environ.setdefault("MPLCONFIGDIR", str(S / "artifacts" / "tmp" / "mpl"))

ORDER = ["baseline", "aes", "inmem", "inmem_low", "inmem_mac1m", "inmem_mac256k", "inmem_mac128k", "inmem_mac32k", "inmem_mac0",
         "inmem_cost", "inmem_cost_mac1m", "inmem_cost_mac256k", "inmem_cost_mac128k", "inmem_cost_mac0",
         "tree_b4", "tree_b4_m80", "tree_b4_mac", "tree_b6", "tree_b6_mac"]
LABEL = {
    "baseline": "Unpro-\ntected", "aes": "C\n(AES\nonly)", "inmem": "InMem\nMAC on\nchip",
    "inmem_mac1m": "InMem\n1 MiB\nstore", "inmem_mac256k": "InMem\n256 KiB\nstore",
    "inmem_mac128k": "InMem\n128 KiB\nstore", "inmem_mac32k": "InMem\n32 KiB\nstore",
    "inmem_mac0": "InMem\nno store",
    "inmem_low": "InMem\nMAC_old\nin LLC",
    "inmem_cost": "MAC_old\nin LLC", "inmem_cost_mac1m": "1 MiB\nstore",
    "inmem_cost_mac256k": "256 KiB\nstore", "inmem_cost_mac128k": "128 KiB\nstore",
    "inmem_cost_mac0": "no\nstore", "tree_b4_m80": "B4 tree\n80 ns miss\n(sim)",
    "tree_b4": "B4 tree\n8/8\n(sim)", "tree_b6": "B6 tree\n128/128\n(sim)",
    "tree_b4_mac": "B4 tree\n+ check\n(sim)", "tree_b6_mac": "B6 tree\n+ check\n(sim)",
}
# reference palette (dataviz references/palette.md), light mode
SERIES_1 = "#257de0"
SERIES_3 = "#00b894"   # categorical slot 3: InMem under the eval_patch cost model
COST = lambda v: v.startswith("inmem_cost")
SERIES_2, SERIES_2_LIGHT = "#f47230", "#fbd2bd"   # categorical slot 2 (analytic), light tint for the fill
TEXT_1, TEXT_2, GRID = "#191919", "#666666", "#e5e5e5"


def stats(path):
    vals = {}
    with open(path) as f:
        for line in f:
            p = line.split()
            if len(p) >= 2:
                try:
                    vals[p[0]] = float(p[1])
                except ValueError:
                    pass
    return vals


def done(d):
    st = d / "status.txt"
    return st.exists() and st.read_text().strip() == "0" and (d / "stats.txt").exists() and \
        "board.processor.switch" in (d / "stats.txt").read_text()


def collect():
    rows = []
    for d in sorted(RUNS.glob("*" + SUFFIX)):
        if not done(d):
            continue
        v = d.name[: -len(SUFFIX)]
        s = stats(d / "stats.txt")
        ms = lambda key: sum(val for k, val in s.items()
                             if re.fullmatch(rf"board\.memory\.node1_mac_store_links\d+\.{key}", k))
        insts = s.get("board.processor.switch.core.commitStats0.numInsts", float("nan"))
        misses, hits = ms("writeMisses"), ms("writeHits")
        ts = lambda key: sum(val for k, val in s.items() if re.fullmatch(rf"board\.memory\.node[01]_tree\.{key}", k))
        tacc = ts("ctrHits") + ts("ctrMisses")
        rows.append({
            "variant": v,
            "tree_ctr_miss_pct": ts("ctrMisses") / tacc * 100 if tacc else "",
            "tree_meta_fetches_pki": sum(val for k, val in s.items() if re.fullmatch(r"board\.memory\.node[01]_tree\.fetchesPerLevel::\d+", k)) / insts * 1000 if tacc else "",
            "tree_meta_writebacks": ts("metaWritebacks") if tacc else "",
            "ipc": s.get("board.processor.switch.core.ipc", float("nan")),
            "insts": insts,
            "write_hits": hits, "write_misses": misses,
            "mac_fetches": ms("macFetches"),
            "mac_fetches_pki": ms("macFetches") / insts * 1000 if insts == insts and insts else 0.0,
            "write_miss_rate_pct": misses / (hits + misses) * 100 if hits + misses else 0.0,
            "avg_fetch_wait_ns": ms("fetchStallTicks") / misses / 1000 if misses else 0.0,
            "held_behind_fetch": ms("heldBehindFetch"),
            "cxl_m2s_flits": s.get("board.memory.slow_cxl_link.m2sFlits", float("nan")),
            "cxl_s2m_flits": s.get("board.memory.slow_cxl_link.s2mFlits", float("nan")),
            "llc_misses": sum(val for k, val in s.items()
                              if re.fullmatch(r"board\.cache_hierarchy\.ruby_system\.l3_controllers\d*\.L2cache\.m_demand_misses", k)),
            "dram_rd_bytes": sum(val for k, val in s.items() if re.fullmatch(r"board\.memory\..*\.dram\.bytesRead::total", k)),
            "dram_wr_bytes": sum(val for k, val in s.items() if re.fullmatch(r"board\.memory\..*\.dram\.bytesWritten::total", k)),
            "wall_min": (int((d / "end_time_epoch.txt").read_text()) - int((d / "start_time_epoch.txt").read_text())) / 60
            if (d / "end_time_epoch.txt").exists() else float("nan"),
        })
    rows.sort(key=lambda r: ORDER.index(r["variant"]) if r["variant"] in ORDER else 99)
    return rows


def pending(rows):
    have = {r["variant"] for r in rows}
    out = []
    for line in QUEUE.read_text().splitlines():
        p = line.split()
        p = p[-2:] if len(p) == 3 else p   # Step 21 jobs.txt: "<cfg> <kernel> <variant>"
        if len(p) == 2 and not line.startswith("#") and p[0] == "stream" and p[1] not in have:
            out.append(p[1])
    return out


# ---------------------------------------------------------------- analytic baselines (NOT simulations)
# Same schemes and parameters as step_17_section2_baselines/scripts/tree_model.py (B3/B2/B4/B5/B6/B8/B9), adapted
# to STREAM and calibrated ONLY on STREAM's own measured points:
#   CPI_B0 = baseline, CPI_C = aes; m = LLC misses/inst (aes run); w = DRAM bytes written / read (aes run);
#   eps = (CPI_C - CPI_B0) / 40 ns  (CPI per ns added to every miss);
#   c_req = (CPI_inmem_mac0 - CPI_inmem) / (MAC fetches/inst)  (CPI per extra overlapped request, measured on
#           STREAM: inmem_mac0 adds exactly one hidden request per CXL write; replaces Step 17's B2-based value).
# Streaming access (instead of Step 17's uniform-random access): a counter line serves ctr consecutive data
# lines, so per data miss level i of the tree is fetched with probability q_i / (ctr * arity^i), q_i = uncached
# fraction of level i (128 KiB metadata cache filled top-down, root on chip); tree cost per Step 17 tree_model.py,
# recalibrated on the simulated trees: bar = 40 ns read stall on a metadata miss, whisker = + c_req per metadata
# request. Toleo: one version per 4 KiB page
# (1/64 per data miss), bar / whisker = Step 17 lo / hi.
CACHE_LINES, CAP = 128 * 1024 // 64, 16 * 2**30
_spec = importlib.util.spec_from_file_location(
    "tree_model", Path(__file__).resolve().parents[2] / "step_17_section2_baselines/scripts/tree_model.py")
TM = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(TM)
STREAM_FOOTPRINT = 3 * (1 << 21) * 8
TREES = {"B4": ("SGX\nMEE", 8, 8), "B5": ("BMT\nsplit", 64, 8), "B6": ("Morph-\nable", 128, 128)}


def stream_calib(by):
    need = ("baseline", "aes", "inmem", "inmem_mac0")
    if not all(k in by for k in need):
        return None
    cpi = lambda v: 1 / by[v]["ipc"]
    c = by["aes"]
    m = c["llc_misses"] / c["insts"]
    w = c["dram_wr_bytes"] / c["dram_rd_bytes"] if c["dram_rd_bytes"] else 0.0
    f = by["inmem_mac0"]["mac_fetches"] / by["inmem_mac0"]["insts"]
    return dict(cpi_b0=cpi("baseline"), cpi_c=cpi("aes"), m=m, w=w, eps=(cpi("aes") - cpi("baseline")) / 40.0,
                c_req=(cpi("inmem_mac0") - cpi("inmem")) / f if f else 0.0)


def tree_levels(ctr, arity):
    sizes, n = [], math.ceil(STREAM_FOOTPRINT / (64 * ctr))
    depth, ncap = 0, math.ceil(CAP / (64 * ctr))
    while ncap > 1:
        ncap, depth = math.ceil(ncap / arity), depth + 1
    for i in range(depth):           # levels 0..depth-1; the root (level depth) is on chip
        sizes.append(n)
        n = max(1, math.ceil(n / arity))
    left, q = CACHE_LINES, [1.0] * len(sizes)
    for i in reversed(range(len(sizes))):   # fill top-down
        take = min(left, sizes[i])
        q[i] = 1 - take / sizes[i]
        left -= take
    return [q[i] / (ctr * arity ** i) for i in range(len(sizes))]


def analytic(cal):
    if not cal:
        return []
    ov = lambda cpi: (cpi / cal["cpi_b0"] - 1) * 100
    m, w, eps, c_req, cpi_c = cal["m"], cal["w"], cal["eps"], cal["c_req"], cal["cpi_c"]
    out = [("B3", "TDX\n+10 ns", ov(cpi_c + eps * 10), ov(cpi_c + eps * 10))]
    cpi_b2 = cpi_c + c_req * m * (1 + w)
    out.append(("B2", "C+I\nsep. MAC", ov(cpi_b2), ov(cpi_b2)))
    sim = TM.sim_point("stream", "tree_b4")
    for key, (lab, ctr, ar) in TREES.items():
        lo, hi = TM.estimate_stream(dict(cal, eps_ns=eps), sim["wb"] if sim else 0.0, tree_levels(ctr, ar))
        out.append((key, lab, lo, hi))
    p = 1 / 64
    traffic = c_req * m * p * (1 + w)
    exposed = sum(max(0.0, 2 * 95.0 + 15.0 - t) for t in (150.0, 270.0)) / 2
    out.append(("B8", "Toleo", ov(cpi_c + traffic), ov(cpi_b2 + traffic + eps * p * exposed)))
    d = 0.960 if m * 1000 >= 40 else (0.959 if m * 1000 >= 10 else 0.980)
    mac = c_req * m * (1 + w)
    for key, lab, hbm in (("B9", "Shield-\nCXL", False), ("B9+HBM", "Shield-\nCXL", True)):
        h = min(1.0, 256 * 2**20 / STREAM_FOOTPRINT) if hbm else 0.0
        lat = eps * 60.0 * (1 - h)
        out.append((key, lab, ov((cpi_c + lat) / d), ov((cpi_c + lat + mac) / d / (0.955 if hbm else 0.925))))
    return out


def main():
    OUT.mkdir(parents=True, exist_ok=True)
    rows = collect()
    by = {r["variant"]: r for r in rows}
    ref = "baseline" if "baseline" in by else ("inmem" if "inmem" in by else None)
    for r in rows:
        r["overhead_vs_baseline_pct"] = (by["baseline"]["ipc"] / r["ipc"] - 1) * 100 if "baseline" in by else ""
        r["ipc_rel_to_inmem"] = r["ipc"] / by["inmem"]["ipc"] if "inmem" in by else ""
    cal = stream_calib(by)
    est = analytic(cal) if ref == "baseline" else []
    (OUT / "stream_analytic_estimates.json").write_text(json.dumps(
        {"calibration": cal, "estimates_pct": {k: [round(lo, 2), round(hi, 2)] for k, _, lo, hi in est}}, indent=1))

    cols = ["variant", "ipc", "overhead_vs_baseline_pct", "ipc_rel_to_inmem", "insts", "write_hits", "write_misses",
            "write_miss_rate_pct", "mac_fetches", "mac_fetches_pki", "avg_fetch_wait_ns", "held_behind_fetch",
            "cxl_m2s_flits", "cxl_s2m_flits", "tree_ctr_miss_pct", "tree_meta_fetches_pki", "tree_meta_writebacks", "wall_min"]
    with open(OUT / "stream_macstore.csv", "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=cols)
        w.writeheader()
        for r in rows:
            w.writerow({c: r.get(c, "") for c in cols})
    fmt = lambda x, n=3: f"{x:.{n}f}" if isinstance(x, float) else str(x)
    md = ["| variant | IPC | overhead vs unprotected (%) | IPC / InMem | write-miss rate (%) | MAC fetches / 1k inst | avg wait per fetch (ns) |",
          "|---|---|---|---|---|---|---|"]
    for r in rows:
        md.append(f"| {r['variant']} | {fmt(r['ipc'], 4)} | {fmt(r['overhead_vs_baseline_pct'], 2)} | "
                  f"{fmt(r['ipc_rel_to_inmem'], 4)} | {fmt(r['write_miss_rate_pct'], 1)} | {fmt(r['mac_fetches_pki'], 2)} | "
                  f"{fmt(r['avg_fetch_wait_ns'], 1)} |")
    pend = pending(rows)
    md.append("")
    md.append(f"Pending: {', '.join(pend) if pend else 'none'}")
    (OUT / "stream_macstore.md").write_text("\n".join(md) + "\n")

    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    from matplotlib.patches import FancyBboxPatch  # noqa: F401  (kept for parity with Step 17 figures)

    plt.rcParams.update({"font.size": 9, "axes.edgecolor": GRID, "axes.labelcolor": TEXT_2,
                         "xtick.color": TEXT_2, "ytick.color": TEXT_2, "text.color": TEXT_1})
    fig, (a1, a2) = plt.subplots(1, 2, figsize=(max(15, 0.62 * (len(rows) + 8) + 6), 5.4),
                                  gridspec_kw={"width_ratios": [max(2.3, (len(rows) + 8) / 9), 1.6]})
    names = [r["variant"] for r in rows]
    x = list(range(len(rows)))
    # panel (b) excludes Unprotected and C: they have no MAC_old to fetch.

    def style(ax, nm):
        ax.spines[["top", "right"]].set_visible(False)
        ax.yaxis.grid(True, color=GRID, linewidth=0.8)
        ax.set_axisbelow(True)
        ax.set_xticks(list(range(len(nm))))
        ax.set_xticklabels([LABEL.get(n, n) for n in nm], fontsize=7)

    if ref == "baseline":
        vals = [r["overhead_vs_baseline_pct"] for r in rows]
        a1.set_ylabel("IPC overhead vs unprotected (%)")
        a1.set_title("(a) STREAM slowdown (lower is better)", loc="left", fontsize=10)
        lab = lambda v: f"{v:.1f}%"
    elif ref == "inmem":
        vals = [r["ipc_rel_to_inmem"] for r in rows]
        a1.set_ylabel("IPC relative to InMem (MAC always on chip)")
        a1.set_title("(a) STREAM IPC relative to InMem (higher is better)", loc="left", fontsize=10)
        lab = lambda v: f"{v:.3f}"
    else:
        vals, lab = [r["ipc"] for r in rows], (lambda v: f"{v:.3f}")
        a1.set_ylabel("IPC")
        a1.set_title("(a) STREAM IPC", loc="left", fontsize=10)
    if rows:
        b = a1.bar(x, vals, width=0.6, color=[SERIES_3 if COST(r["variant"]) else SERIES_1 for r in rows],
                   edgecolor="white", linewidth=1)
        for rect, v, r in zip(b, vals, rows):
            is_ref = r["variant"] == ref
            t = (f"reference\n(IPC {r['ipc']:.3f})" if is_ref else lab(v))
            a1.annotate(t, (rect.get_x() + rect.get_width() / 2, max(v, 0) if not is_ref else 0),
                        xytext=(0, 3), textcoords="offset points", ha="center", fontsize=8,
                        color=TEXT_2 if is_ref else TEXT_1)
        top = max(vals)
        n0 = len(rows)
        for j, (key, lab_a, lo, hi) in enumerate(est):
            xa = n0 + 0.4 + j
            a1.bar(xa, lo, width=0.6, color=SERIES_2_LIGHT, edgecolor=SERIES_2, hatch="///", linewidth=0.8,
                   label="analytic estimate (bar: lo, whisker: hi)" if j == 0 else None)
            if hi > lo + 0.05:
                a1.errorbar(xa, lo, yerr=[[0], [hi - lo]], fmt="none", ecolor=TEXT_1, elinewidth=0.9, capsize=3)
            a1.annotate(f"{lo:.1f}%" + (f"\nto {hi:.1f}%" if hi > lo + 0.05 else ""), (xa, hi), xytext=(0, 3),
                        textcoords="offset points", ha="center", fontsize=7, color=TEXT_1)
            top = max(top, hi)
        if est:
            b[0].set_label("measured (gem5)")
            nb = [bb for bb, r in zip(b, rows) if COST(r["variant"])]
            if nb:
                nb[0].set_label("measured, InMem under the eval_patch cost model")
            a1.axvline(n0 - 0.2, color=GRID, linewidth=1)
            a1.legend(loc="upper left", fontsize=7.5, frameon=False)
        a1.set_ylim(0, max(top * 1.15, 1e-9))
    style(a1, names)
    if est:
        a1.set_xticks(list(range(len(rows))) + [len(rows) + 0.4 + j for j in range(len(est))])
        a1.set_xticklabels([LABEL.get(n, n) for n in names] + [f"{k}*\n{l}" for k, l, _, _ in est], fontsize=7.5)

    brows = [r for r in rows if r["variant"] in ("inmem", "inmem_cost") or r["variant"].startswith(("inmem_mac", "inmem_cost_mac"))]
    pki = [r["mac_fetches_pki"] for r in brows]
    if brows:
        bx = list(range(len(brows)))
        b = a2.bar(bx, pki, width=0.6, color=[SERIES_3 if COST(r["variant"]) else SERIES_1 for r in brows],
                   edgecolor="white", linewidth=1)
        for rect, r in zip(b, brows):
            if r["variant"] in ("inmem", "inmem_cost"):
                t, col = "0\n(assumed)", TEXT_2
            elif r["mac_fetches_pki"] == 0:
                t, col = "0", TEXT_1
            else:
                t, col = f"{r['mac_fetches_pki']:.2f}\n{r['write_miss_rate_pct']:.0f}% of writes", TEXT_1
            a2.annotate(t, (rect.get_x() + rect.get_width() / 2, rect.get_height()), xytext=(0, 3),
                        textcoords="offset points", ha="center", fontsize=7, color=col)
        a2.set_ylim(0, max(max(pki) * 1.3, 1))
    a2.set_ylabel("MAC_old fetches per 1000 instructions")
    a2.set_title("(b) Extra MAC_old fetches over CXL (InMem variants)", loc="left", fontsize=10)
    style(a2, [r["variant"] for r in brows])

    note = ("gem5 FS, 1 core, STREAM copy/scale/add/triad, 3 x 16 MiB arrays, pages interleaved local/CXL; "
            "ROI = exactly 1 STREAM iteration (50.3M inst) after 20M warmup, restored from one ROI checkpoint. "
            "Checkpoint path validated against the full flow (baseline IPC within 0.03%). "
            "* = analytic estimate, not simulated: Step 17 tree_model.py schemes in streaming form, calibrated on STREAM's "
            "measured baseline/aes/inmem/inmem_mac0 (stream_analytic_estimates.json); trees checked against the simulated points (see "
            "step_17 README). (sim) = simulated counter tree (IntegrityTreeMemLink, 64 KiB metadata cache per node, levels fetched in parallel).")
    if pend:
        note += f"  Pending: {', '.join(pend)}."
    fig.text(0.01, 0.005, note, fontsize=6.8, color=TEXT_2, wrap=True, va="bottom")
    fig.tight_layout(rect=(0, 0.07, 1, 1))
    for ext in ("pdf", "png"):
        fig.savefig(OUT / f"stream_macstore.{ext}", dpi=170)
    print(f"{len(rows)} finished point(s): {', '.join(names) or 'none'}; pending: {', '.join(pend) or 'none'}")
    print(f"wrote {OUT}/stream_macstore.{{pdf,png,csv,md}}")


if __name__ == "__main__":
    sys.exit(main())
