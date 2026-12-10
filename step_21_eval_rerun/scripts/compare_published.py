#!/usr/bin/env python3
"""Compare our baseline overheads with numbers published for the same schemes.

Inputs (all tracked):
  step_21_eval_rerun/scripts/published_numbers.csv   hand-entered published numbers, one row each, with section/figure
  results/section2_baselines/overheads.csv           Step 21 GAPBS IPCs (BC, PR, PR-SPMV)
  results/mac_store/stream_macstore.csv              Step 21 STREAM IPCs
  results/section2_baselines/tree_estimates.json     analytical Toleo / ShieldCXL estimates (Step 17 model)
  results/section2_baselines/tree_capacity_scaling_model.csv   analytical trees vs capacity (C2)

Outputs (default results/validation/): published_comparison.{csv,md,pdf,png}

Every number is a slowdown in our convention, (IPC_ref / IPC_x - 1) x 100. Published values stated in another form
are converted in published_numbers.csv (column `conversion`). Our side is a range over the kernels that have the
variant (BC, PR, PR-SPMV, STREAM), unless the published row names kernels.
"""
import argparse
import csv
import json
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]  # repo root
RES = REPO / "results"

AES_NS = 40.0                 # our AES latency (Step 16 `aes` variant)
PUB_AES_NS = (12.5, 17.8)     # SecDDR 40 cyc @ 3.2 GHz, Toleo 40 cyc @ 2.25 GHz
MEAN_MISS_NS = 210.0          # mean of 150 ns local and 270 ns CXL unloaded miss (tree_model.py L_mem)
CAP_16G = 17179869184         # capacity row of the C2 model closest to the papers' 16 GB
CAL_KERNEL = "pr_spmv"        # the C2 model is calibrated on PR-SPMV (tree_model.py)

METRIC_LABEL = {
    "inmem_vs_c": "InMem vs B1 (IPC_B1/IPC_InMem)",
    "inmem_cost256_vs_c": "InMem, cost model, 256 KiB store vs B1",
    "c_vs_b0": "B1 (40 ns AES) vs B0",
    "c_vs_b0_scaled": "B1 rescaled to 12.5-17.8 ns AES vs B0 (est.)",
    "aes_read_latency": "40 ns AES / 210 ns mean miss (configured)",
    "b2_vs_b0": "B2 (C + separate MAC) vs B0",
    "b2_vs_c": "B2 vs B1 (= B3 at 0 ns verify)",
    "b4_vs_c": "B4 SGX tree, simulated, vs B1",
    "b6_vs_c": "B6 Morphable-shaped tree, simulated, vs B1",
    "b4_model16g_vs_c": "B4 model at 16 GiB vs B1",
    "b6_model16g_vs_c": "B6 model at 16 GiB vs B1",
    "b5_model16g_vs_b0": "B5 split-64 model at 16 GiB vs B0",
    "b6_vs_b4": "B4 vs B6, simulated (IPC_B6/IPC_B4)",
    "toleo_vs_b2": "Toleo estimate vs B2",
    "shieldcxl_vs_b0": "ShieldCXL estimate, no cache, vs B0",
    "shieldcxl_hbm_vs_b0": "ShieldCXL estimate + HBM cache vs B0",
}
KLAB = {"bc": "BC", "pr": "PR", "pr_spmv": "PR-SPMV", "stream": "STREAM"}


def load_ipcs():
    ipc = {}
    with open(RES / "section2_baselines/overheads.csv") as f:
        for r in csv.DictReader(f):
            ipc[(r["kernel"], r["variant"])] = float(r["ipc"])
    with open(RES / "mac_store/stream_macstore.csv") as f:
        for r in csv.DictReader(f):
            ipc[("stream", r["variant"])] = float(r["ipc"])
    return ipc


def ratio(ipc, k, ref, var):
    """Slowdown of `var` relative to `ref` on kernel k, or None if either is missing."""
    if (k, ref) in ipc and (k, var) in ipc:
        return (ipc[(k, ref)] / ipc[(k, var)] - 1) * 100
    return None


def our_values(metric, ipc, est, cap):
    """{label: value} for one of our metrics; label is a kernel (or kernel + bound)."""
    kernels = ["bc", "pr", "pr_spmv", "stream"]
    pairs = {
        "inmem_vs_c": ("aes", "inmem"), "inmem_cost256_vs_c": ("aes", "inmem_cost_mac256k"),
        "c_vs_b0": ("baseline", "aes"), "b2_vs_b0": ("baseline", "aes_mac"), "b2_vs_c": ("aes", "aes_mac"),
        "b4_vs_c": ("aes", "tree_b4"), "b6_vs_c": ("aes", "tree_b6"), "b6_vs_b4": ("tree_b6", "tree_b4"),
    }
    out = {}
    if metric in pairs:
        ref, var = pairs[metric]
        for k in kernels:
            v = ratio(ipc, k, ref, var)
            if v is not None:
                out[k] = v
    elif metric == "c_vs_b0_scaled":
        for k in kernels:
            v = ratio(ipc, k, "baseline", "aes")
            if v is not None:
                for ns in PUB_AES_NS:
                    out[f"{k} @{ns} ns"] = v * ns / AES_NS
    elif metric == "aes_read_latency":
        out["config"] = AES_NS / MEAN_MISS_NS * 100
    elif metric in ("b4_model16g_vs_c", "b6_model16g_vs_c", "b5_model16g_vs_b0"):
        scheme = {"b4": "B4_sgx_mee", "b6": "B6_morphable", "b5": "B5_split64"}[metric[:2]]
        lo, hi = cap[(scheme, CAP_16G)]
        if metric.endswith("_vs_c"):
            c = ratio(ipc, CAL_KERNEL, "baseline", "aes")
            lo, hi = [((1 + x / 100) / (1 + c / 100) - 1) * 100 for x in (lo, hi)]
        out["16 GiB lo"], out["16 GiB hi"] = lo, hi
    elif metric == "toleo_vs_b2":
        for k, d in est.items():
            b2 = ratio(ipc, k, "baseline", "aes_mac")
            for tag, x in zip(("lo", "hi"), d["B8_toleo"]):
                out[f"{k} {tag}"] = ((1 + x / 100) / (1 + b2 / 100) - 1) * 100
    elif metric in ("shieldcxl_vs_b0", "shieldcxl_hbm_vs_b0"):
        key = "B9_shieldcxl" if metric == "shieldcxl_vs_b0" else "B9_shieldcxl_hbm"
        for k, d in est.items():
            for tag, x in zip(("lo", "hi"), d[key]):
                out[f"{k} {tag}"] = x
    else:
        raise KeyError(metric)
    return out


def verdict(olo, ohi, plo, phi):
    if olo <= phi + 1e-9 and ohi >= plo - 1e-9:
        return "overlaps"
    gap = plo - ohi if ohi < plo else olo - phi
    side = "lower" if ohi < plo else "higher"
    if gap <= 2.0:
        return f"close ({side}, {gap:.1f} pp)"
    return f"ours {side} by {gap:.1f} pp"


def fmt_range(lo, hi):
    lo, hi = lo + 0.0 if round(lo, 1) else 0.0, hi + 0.0 if round(hi, 1) else 0.0  # no "-0.0"
    return f"{lo:.1f} %" if abs(hi - lo) < 0.05 else f"{lo:.1f}–{hi:.1f} %"


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--out", type=Path, default=RES / "validation")
    args = ap.parse_args()
    args.out.mkdir(parents=True, exist_ok=True)

    ipc = load_ipcs()
    est = json.loads((RES / "section2_baselines/tree_estimates.json").read_text())
    cap = {}
    with open(RES / "section2_baselines/tree_capacity_scaling_model.csv") as f:
        for r in csv.DictReader(f):
            cap[(r["scheme"], int(r["capacity_bytes"]))] = (float(r["overhead_lo_pct"]), float(r["overhead_hi_pct"]))
    with open(Path(__file__).with_name("published_numbers.csv")) as f:
        pub = list(csv.DictReader(f))

    rows = []
    for p in pub:
        plo, phi = float(p["pub_lo_pct"]), float(p["pub_hi_pct"])
        want = [k for k in p["kernels"].split(";") if k]
        for m in p["our_metrics"].split(";"):
            vals = our_values(m, ipc, est, cap)
            if want:
                vals = {k: v for k, v in vals.items() if k.split()[0] in want}
            olo, ohi = min(vals.values()), max(vals.values())
            rows.append(dict(id=p["id"], comparison=p["comparison"], paper=p["paper"], where=p["where"],
                             pub_lo_pct=plo, pub_hi_pct=phi, read_from_figure=p["read_from_figure"],
                             our_metric=m, our_label=METRIC_LABEL[m], our_lo_pct=round(olo, 3),
                             our_hi_pct=round(ohi, 3),
                             our_values="; ".join(f"{KLAB.get(k.split()[0], k.split()[0])}"
                                                  f"{(' ' + ' '.join(k.split()[1:])) if len(k.split()) > 1 else ''}"
                                                  f" {v:.2f}" for k, v in vals.items()),
                             verdict=verdict(olo, ohi, plo, phi), independent=p["independent"], note=p["note"]))

    with open(args.out / "published_comparison.csv", "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0]))
        w.writeheader()
        w.writerows(rows)

    md = ["# Our baselines vs published numbers", "",
          "Generated by `step_21_eval_rerun/scripts/compare_published.py` from `published_numbers.csv` (same folder) "
          "and the tracked Step 21 results. All values are slowdowns, `(IPC_ref / IPC_x − 1) × 100`. "
          "\"Ours\" is the range over the kernels that have the variant (BC, PR, PR-SPMV, STREAM). "
          "Exact quotes, conversions and per-kernel values are in `published_comparison.csv`.", "",
          "| ID | Comparison | Published | Source | Ours | Our metric | Verdict |",
          "|---|---|---|---|---|---|---|"]
    for r in rows:
        star = " (read from figure)" if r["read_from_figure"] == "yes" else ""
        md.append(f"| {r['id']} | {r['comparison']} | {fmt_range(r['pub_lo_pct'], r['pub_hi_pct'])}{star} | "
                  f"{r['paper']}, {r['where']} | {fmt_range(r['our_lo_pct'], r['our_hi_pct'])} | {r['our_label']} | "
                  f"{r['verdict']} |")
    md += ["", "## Notes per published number", ""]
    for p in pub:
        md.append(f"- **{p['id']}** ({p['paper']}, {p['where']}): \"{p['stated']}\". Conversion: {p['conversion']}. "
                  f"Independent of our model inputs: {p['independent']}. {p['note']}")
    (args.out / "published_comparison.md").write_text("\n".join(md) + "\n")

    plot(rows, args.out)
    print(f"wrote {len(rows)} rows to {args.out}")


def plot(rows, out):
    import matplotlib
    matplotlib.use("Agg")
    matplotlib.rcParams["svg.hashsalt"] = "inmem"
    import matplotlib.pyplot as plt
    PUB, OURS, INK, INK2, GRID = "#f47230", "#257de0", "#191919", "#666666", "#e6e6e6"
    n = len(rows)
    fig, ax = plt.subplots(figsize=(10, 0.36 * n + 1.3))
    for i, r in enumerate(rows):
        y = n - 1 - i
        for lo, hi, col, dy in ((r["pub_lo_pct"], r["pub_hi_pct"], PUB, 0.13),
                                (r["our_lo_pct"], r["our_hi_pct"], OURS, -0.13)):
            if hi - lo < 0.3:
                ax.plot([lo], [y + dy], "o", ms=6, color=col, mec="white", mew=1)
            else:
                ax.plot([lo, hi], [y + dy, y + dy], color=col, lw=4, solid_capstyle="round")
    ax.set_yticks(range(n))
    ax.set_yticklabels([f"{r['id']}  {r['our_label']}" for r in reversed(rows)], fontsize=8, color=INK)
    ax.set_xlabel("slowdown, (IPC_ref / IPC_x − 1) × 100  [%]", color=INK2, fontsize=9)
    ax.set_xlim(-2, 120)
    ax.grid(axis="x", color=GRID, lw=0.8)
    ax.set_axisbelow(True)
    for s in ("top", "right", "left"):
        ax.spines[s].set_visible(False)
    ax.spines["bottom"].set_color(GRID)
    ax.tick_params(axis="x", colors=INK2, labelsize=8)
    ax.tick_params(axis="y", length=0)
    ax.plot([], [], color=PUB, lw=4, label="published (range or value)")
    ax.plot([], [], color=OURS, lw=4, label="ours (range over kernels)")
    ax.legend(loc="lower right", fontsize=8, frameon=False)
    ax.set_title("Our baseline overheads vs published numbers (IDs: results/validation/published_comparison.md)",
                 fontsize=10, color=INK, loc="left")
    fig.tight_layout()
    fig.savefig(out / "published_comparison.pdf", metadata={"CreationDate": None})
    fig.savefig(out / "published_comparison.png", dpi=150)
    plt.close(fig)


if __name__ == "__main__":
    main()
