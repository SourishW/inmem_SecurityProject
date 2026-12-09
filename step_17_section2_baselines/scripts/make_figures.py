"""Regenerate Step 17 outputs: merged overhead table + Fig 4 (and Fig 3 model) PDFs.

Called by driver.sh after every gem5 point; safe to run by hand at any time:
    /usr/bin/python3 -I step_17_section2_baselines/scripts/make_figures.py
Re-executes itself under the repo venv (tools/venv, which has matplotlib) with MPLCONFIGDIR inside the repo,
so nothing is written outside the repository.

Inputs
  * Original Figure-4 reproduction (Nov 3, ssw969 runs, PR-SPMV only):
      artifacts/figures/gapbs_interleave_ipc/gapbs_ipc_results.csv
  * New Step 17 points, parsed by step_16's parse_gapbs_ipc_stats.py:
      step_17_section2_baselines/artifacts/parsed/gapbs_ipc_results.csv
  * Optional analytical tree estimates (B4/B5/B6) from tree_model.py:
      artifacts/figures/section2_baselines/tree_estimates.json
Outputs (artifacts/figures/section2_baselines/)
  * overheads.csv / overheads.md     merged IPC + overhead per (kernel, variant), with data source
  * repro_check.txt                  new-vs-original IPC for points measured in both
  * fig4_gapbs_overhead.pdf          measured bars only (report Fig 4 style + B3)
  * fig4_gapbs_overhead_with_tree_estimates.pdf   + analytical B4/B5/B6 ranges (if estimates exist)
"""
import csv, json, math, os, subprocess, sys  # noqa
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]  # repo root
S17 = REPO / "step_17_section2_baselines"
VENV_PY = REPO / "tools/venv/bin/python"
FIG = Path(os.environ.get("S17_FIG", REPO / "artifacts/figures/section2_baselines"))  # Step 21 overrides
OLD_CSV = Path(os.environ.get("S17_OLD_CSV", REPO / "artifacts/figures/gapbs_interleave_ipc/gapbs_ipc_results.csv"))
NEW_CSV = Path(os.environ.get("S17_NEW_CSV", S17 / "artifacts/parsed/gapbs_ipc_results.csv"))
TREE_JSON = FIG / "tree_estimates.json"

try:
    import matplotlib
except ImportError:  # re-exec under the repo venv; keep every write inside the repo
    env = dict(os.environ, MPLCONFIGDIR=str(S17 / "artifacts/mplconfig"), PYTHONDONTWRITEBYTECODE="1")
    os.execve(str(VENV_PY), [str(VENV_PY), "-I", __file__, *sys.argv[1:]], env)

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402

KERNELS = [("bc", "BC"), ("pr", "PR"), ("pr_spmv", "PR-SPMV")]
# (variant, label, colour, hatch) in plotting order. B3 at 0 ns verify latency is identical to C (aes).
VARIANTS = [
    ("aes", "C (B1)", "#4C72B0", ""),
    ("tdx_ci_v10", "C+I, MAC in ECC, +10 ns verify (B3)", "#8C8C8C", "//"),
    ("aes_mac", "C+I, separate MAC request (B2)", "#DD8452", ""),
    ("inmem", "InMem (perf. = SecDDR/B7 at 1 core)", "#55A868", ""),
    ("inmem_low", "InMem(Resize)", "#C44E9B", ""),
    # Step 21: InMem under the eval_patch cost model (host AES + MAC verify, ECC-chip CAS + pad AES)
    ("inmem_cost", "InMem(Resize), cost model", "#7A1F5C", "\\\\"),
    ("inmem_cost_mac256k", "InMem, 256 KiB MAC_old store, cost model", "#2E6B3A", "\\\\"),
    ("tree_b4", "SGX MEE tree (B4, simulated, no MAC check)", "#5E4B36", ""),
    ("tree_b4_mac", "SGX MEE tree (B4, simulated) + 10 ns check on all reads", "#A08A6E", "//"),
    ("tree_b6", "Morphable-shaped tree (B6, simulated, no MAC check, no overflow)", "#4B3F8F", ""),
    ("tree_b6_mac", "Morphable-shaped tree (B6, simulated) + 10 ns check on all reads", "#9A8FD1", "//"),
]
TREES = [("B4_sgx_mee", "SGX MEE tree (B4, model)", "#937860"),
         ("B5_split64", "Split-counter BMT (B5, model)", "#DA8BC3"),
         ("B6_morphable", "Morphable Counters (B6, model)", "#8172B3"),
         ("B8_toleo", "Toleo (B8, model)", "#CCB974"),
         ("B9_shieldcxl", "ShieldCXL, no DRAM cache (B9, model)", "#C0392B"),
         ("B9_shieldcxl_hbm", "ShieldCXL + 256 MB HBM cache (B9, model)", "#E67E22")]


def read(path, source):
    rows = {}
    if path.exists():
        with open(path) as f:
            for r in csv.DictReader(f):
                try:
                    rows[(r["gapbs_kernel"], r["variant"])] = dict(ipc=float(r["ipc"]), source=source,
                                                                   run_dir=r.get("run_dir", ""))
                except (KeyError, ValueError):
                    pass
    return rows


def main():
    FIG.mkdir(parents=True, exist_ok=True)
    old, new = read(OLD_CSV, "nov3_reproduction"), read(NEW_CSV, os.environ.get("S17_SOURCE", "step17"))
    merged = dict(old)
    merged.update(new)  # a new measurement of the same point supersedes the old one

    # Reproducibility: same point measured in both campaigns (gem5 is deterministic -> expect ~identical IPC).
    lines = []
    for key in sorted(set(old) & set(new)):
        o, n = old[key]["ipc"], new[key]["ipc"]
        lines.append(f"{key[0]:8s} {key[1]:12s} original={o:.6f} step17={n:.6f} rel_diff={(n - o) / o * 100:+.4f}%")
    (FIG / "repro_check.txt").write_text("\n".join(lines) + ("\n" if lines else "no overlapping points yet\n"))

    # Overheads relative to the same kernel's baseline: (IPC_base / IPC_variant - 1) * 100 (report definition).
    table = []
    for k, _ in KERNELS:
        base = merged.get((k, "baseline"))
        for v, label, *_ in [("baseline", "Unprotected (B0)")] + VARIANTS:
            r = merged.get((k, v))
            if not r:
                continue
            ovh = (base["ipc"] / r["ipc"] - 1) * 100 if base else float("nan")
            table.append(dict(kernel=k, variant=v, label=label, ipc=r["ipc"], overhead_pct=ovh,
                              source=r["source"], baseline_source=base["source"] if base else ""))
    with open(FIG / "overheads.csv", "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(table[0]) if table else ["kernel"])
        w.writeheader(); w.writerows(table)
    md = ["| kernel | variant | IPC | overhead vs B0 | data |", "|---|---|---|---|---|"]
    def fmt_ovh(t):
        if t["variant"] == "baseline" or math.isnan(t["overhead_pct"]):
            return "—"
        return f"{t['overhead_pct']:.2f} %"
    md += [f"| {t['kernel']} | {t['label']} | {t['ipc']:.6f} | {fmt_ovh(t)} | {t['source']} |" for t in table]
    (FIG / "overheads.md").write_text("\n".join(md) + "\n")

    ovh = {(t["kernel"], t["variant"]): t["overhead_pct"] for t in table if t["variant"] != "baseline"}
    # Analytical B4/B5/B6 estimates, recalibrated on the latest measured points (failure never blocks Fig 4).
    subprocess.run([sys.executable, "-I", str(S17 / "scripts/tree_model.py")], check=False)
    trees = json.loads(TREE_JSON.read_text()) if TREE_JSON.exists() else None
    plot(ovh, None, FIG / "fig4_gapbs_overhead.pdf")
    if trees:
        plot(ovh, trees, FIG / "fig4_gapbs_overhead_with_tree_estimates.pdf")
    fig3 = S17 / "scripts/fig3_model.py"
    if fig3.exists():
        subprocess.run([sys.executable, "-I", str(fig3)], check=False)
    print(f"wrote {len(table)} rows; figures in {FIG}")


def geomean(vals):
    return (math.prod(1 + x / 100 for x in vals) ** (1 / len(vals)) - 1) * 100


def plot(ovh, trees, out):
    groups = [(k, lab) for k, lab in KERNELS if any((k, v) in ovh for v, *_ in VARIANTS)]
    # GeoMean only over kernels where every plotted measured variant is present (no apples-to-oranges).
    full = [k for k, _ in groups if all((k, v) in ovh for v, *_ in VARIANTS)]
    series = [(v, lab, c, h, "measured") for v, lab, c, h in VARIANTS]
    if trees:
        series += [(t, lab, c, "xx", "model") for t, lab, c in TREES]
    cols = [lab for _, lab in groups] + (["GeoMean"] if len(full) >= 2 else [])
    fig, ax = plt.subplots(figsize=(max(7.5, 1.9 * len(cols) * (1.6 if trees else 1)), 3.6))
    width = 0.8 / len(series)
    ymax = 0
    labelled = set()  # label each series on its first drawn bar (not just column 0, which may be "pending")
    def once(lab):
        if lab in labelled:
            return None
        labelled.add(lab); return lab
    for i, (v, lab, c, h, kind) in enumerate(series):
        for j, col in enumerate(cols):
            x = j + (i - (len(series) - 1) / 2) * width
            if kind == "measured":
                if col == "GeoMean":
                    val = geomean([ovh[(k, v)] for k in full])
                else:
                    val = ovh.get((groups[j][0], v))
                if val is None:
                    ax.text(x, 0.3, "pending", rotation=90, ha="center", va="bottom", fontsize=5, color="#999")
                    continue
                ax.bar(x, val, width, color=c, hatch=h, edgecolor="white" if not h else "#444", linewidth=0.4,
                       label=once(lab))
                ymax = max(ymax, val)
            else:
                k = None if col == "GeoMean" else groups[j][0]
                est = (trees.get(k) or {}).get(v) if k else None
                if not est:
                    continue
                lo, hi = est
                # bar = lo, whisker = hi (see tree_model.py)
                ax.bar(x, lo, width, color=c, alpha=0.55, hatch=h, edgecolor="#333",
                       linewidth=0.4, label=once(lab))
                if hi > lo + 0.05:
                    ax.errorbar(x, lo, yerr=[[0], [hi - lo]], fmt="none", ecolor="#222", elinewidth=0.8, capsize=2)
                ymax = max(ymax, min(hi, lo * 3))  # keep measured bars readable if a whisker is huge
    ax.set_xticks(range(len(cols)), cols)
    ax.set_ylabel("Overhead (%)")
    ax.set_ylim(0, max(5, ymax * 1.18))
    ax.yaxis.grid(True, linewidth=0.4, alpha=0.6); ax.set_axisbelow(True)
    # legend above the axes so it never hides the tallest bars
    ax.legend(fontsize=6.5, ncol=2 if not trees else 3, loc="lower left", bbox_to_anchor=(0, 1.01),
              frameon=False, borderaxespad=0)
    note = ("Overhead = IPC_B0/IPC − 1. GAPBS scale 16, 1 core, interleaved pages, 20M warmup, then up to 100M ROI insts (BC/PR/PR-SPMV end earlier). "
            "B3 with 0 ns verify ≡ C.")
    if trees:
        note += ("\nHatched-x bars: ANALYTICAL estimates calibrated on measured points, not simulated (see step_17 README)."
                 "\nTrees: miss rates from this kernel's simulated B4 (so the B4 model bar is in-sample); no check charged; B5 not simulated. Bar = read stall on a "
                 "metadata miss, whisker = + metadata traffic.  Toleo: bar = MAC cached, whisker = B2 MACs "
                 "+ exposed version latency."
                 "\nShieldCXL: bar = skid-mode authentication, whisker = verify-before-use + device MAC accesses; "
                 "HBM variant adds a 256 MB in-package DRAM cache.")
    fig.text(0.01, 0.005, note, fontsize=5.5, color="#444", va="bottom")
    fig.tight_layout(rect=(0, 0.11 if trees else 0.035, 1, 1))
    fig.savefig(out); plt.close(fig)


if __name__ == "__main__":
    main()
