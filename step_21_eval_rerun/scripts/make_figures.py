"""Step 21 figures: everything from the rerun on one binary (eval_patch) and one method (ROI checkpoints).

    tools/venv/bin/python -I step_21_eval_rerun/scripts/make_figures.py

1. Parses the GAPBS / STREAM points (step 16 parser) -> step_21_eval_rerun/artifacts/parsed/gapbs_ipc_results.csv
2. Step 17 figures (Fig 4 GAPBS overheads + tree / Toleo / ShieldCXL estimates, C2, Fig 3 model) from those
   points only (no Nov-3 / Step 17 full-flow data)   -> artifacts/figures/section2_baselines/
3. Step 19 STREAM figure (MAC_old store, simulated trees) from these points -> artifacts/figures/mac_store/
4. New: old InMem model vs eval_patch cost model     -> artifacts/figures/inmem_cost_model/
5. Rerun check: IPC of every point measured both here and in Step 17 / 19 (old_ipcs.csv)
"""
import csv, math, os, re, subprocess, sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]  # repo root
S = REPO / "step_21_eval_rerun"
A = S / "artifacts"
RUNS = A / "runs"
PARSED = A / "parsed"
OUT = REPO / "artifacts/figures/inmem_cost_model"
PY = REPO / "tools/venv/bin/python"
os.environ.setdefault("MPLCONFIGDIR", str(A / "tmp/mpl"))
os.environ["PYTHONDONTWRITEBYTECODE"] = "1"

KERNELS = [("bc", "BC"), ("pr", "PR"), ("pr_spmv", "PR-SPMV"), ("stream", "STREAM")]
# (old-model variant, eval_patch variant, configuration label)
PAIRS = [("inmem_low", "inmem_cost", "MAC_old in LLC\n(InMem Resize, L3 1792 KiB)"),
         ("inmem", "inmem_cost_mac256k", "Dedicated MAC_old store\n(old: unlimited, free; new: 256 KiB)")]
OLD_C, NEW_C = "#257de0", "#f47230"          # categorical slots 1, 2 (dataviz reference palette)
TEXT_1, TEXT_2, GRID = "#191919", "#666666", "#e5e5e5"


def stats(path):
    vals = {}
    for line in open(path, errors="replace"):
        p = line.split()
        if len(p) >= 2:
            try:
                vals[p[0]] = float(p[1])
            except ValueError:
                pass
    return vals


def done(d):
    st = d / "status.txt"
    return st.exists() and st.read_text().strip() == "0" and (d / "stats.txt").exists()


def point(k, v):
    d = RUNS / f"{v}_{k}"
    if not done(d):
        return None
    s = stats(d / "stats.txt")
    tot = lambda pat: sum(x for n, x in s.items() if re.fullmatch(pat, n))
    link = lambda key: tot(rf"board\.memory\.node1_mac_store_links\d*\.{key}")
    dram = lambda key: tot(rf"board\.memory\.slow_ctrls\d*\.dram\.{key}")
    insts = s.get("board.processor.switch.core.commitStats0.numInsts", float("nan"))
    cr, cw = link("cryptoReads"), link("cryptoWrites")
    wb = dram("writeBursts")
    return dict(
        ipc=s.get("board.processor.switch.core.ipc", float("nan")), insts=insts,
        rd_crypto_ns=link("readCryptoTicks") / cr / 1000 if cr else None,
        wr_crypto_ns=link("writeCryptoTicks") / cw / 1000 if cw else None,
        engine_queue_ns=(link("aesQueueTicks") + link("macQueueTicks")) / (cr + cw) / 1000 if cr + cw else None,
        cas_pct=dram("eccCasWrites") / wb * 100 if wb else None,
        pad_stall_ns=dram("eccPadStallTicks") / (dram("readBursts") + wb) / 1000 if wb else None,
        fetch_pki=link("macFetches") / insts * 1000 if insts == insts and insts else None,
        write_miss_pct=(link("writeMisses") / (link("writeHits") + link("writeMisses")) * 100
                        if link("writeHits") + link("writeMisses") else None),
    )


def ovh(k, v):
    b, p = point(k, "baseline"), point(k, v)
    return (b["ipc"] / p["ipc"] - 1) * 100 if b and p else None


def geomean(xs):
    return (math.prod(1 + x / 100 for x in xs) ** (1 / len(xs)) - 1) * 100


def run(cmd, env=None):
    print("+", " ".join(map(str, cmd)))
    r = subprocess.run(list(map(str, cmd)), env=dict(os.environ, **(env or {})))
    if r.returncode:
        print(f"  (exit {r.returncode})")


def step17_19():
    run([sys.executable, "-I", REPO / "step_16_gapbs_interleave_ipc/scripts/parse_gapbs_ipc_stats.py",
         RUNS, "--output-root", PARSED])
    run([sys.executable, "-I", REPO / "step_17_section2_baselines/scripts/make_figures.py"],
        {"S17_NEW_CSV": str(PARSED / "gapbs_ipc_results.csv"), "S17_OLD_CSV": str(A / "no_old_data.csv"),
         "S17_SOURCE": "step21 rerun"})
    run([sys.executable, "-I", REPO / "step_19_mac_store/scripts/make_figures.py"],
        {"S19_RUNS": str(RUNS), "S19_SUFFIX": "_stream", "S19_QUEUE": str(S / "scripts/jobs.txt")})


def rerun_check():
    old = A / "old_ipcs.csv"
    if not old.exists():  # fresh clone: the tracked copy
        old = REPO / "results/step21_ipcs/old_ipcs.csv"
    if not old.exists():
        return
    lines = ["IPC of points measured both in this rerun (eval_patch binary, ROI checkpoint) and before.",
             "Step 19 points used the same method -> expect identical IPC for variants the patch does not change.",
             "Step 17 points were full runs from the boot checkpoint -> expect < 0.1 % (Step 19 validation).", ""]
    for r in csv.DictReader(open(old)):
        p = point(r["kernel"], r["variant"])
        if p:
            o = float(r["ipc"])
            lines.append(f"{r['source']:28s} {r['kernel']:8s} {r['variant']:15s} old={o:.6f} new={p['ipc']:.6f} "
                         f"rel_diff={(p['ipc'] - o) / o * 100:+.4f}%")
    (OUT / "rerun_vs_old.txt").write_text("\n".join(lines) + "\n")


def contribution():
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    plt.rcParams.update({"font.size": 8.5, "axes.edgecolor": GRID, "axes.labelcolor": TEXT_2,
                         "xtick.color": TEXT_2, "ytick.color": TEXT_2, "text.color": TEXT_1})

    rows = []
    for old_v, new_v, conf in PAIRS:
        for k, kl in KERNELS:
            rows.append(dict(config=conf.split("\n")[0], kernel=k, old_variant=old_v, new_variant=new_v,
                             old_ovh=ovh(k, old_v), new_ovh=ovh(k, new_v), c_ovh=ovh(k, "aes")))
    with open(OUT / "inmem_old_vs_new_model.csv", "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0])); w.writeheader(); w.writerows(rows)

    fig = plt.figure(figsize=(11, 7.4))
    gs = fig.add_gridspec(2, 2, height_ratios=[1.35, 1], hspace=0.38, wspace=0.12)
    top = 0
    for j, (old_v, new_v, conf) in enumerate(PAIRS):
        ax = fig.add_subplot(gs[0, j])
        cols, olds, news, cs = [], [], [], []
        for k, kl in KERNELS:
            o, n = ovh(k, old_v), ovh(k, new_v)
            cols.append(kl); olds.append(o); news.append(n); cs.append(ovh(k, "aes"))
        full = [i for i in range(len(cols)) if olds[i] is not None and news[i] is not None]
        if len(full) >= 2:
            cols.append("GeoMean"); olds.append(geomean([olds[i] for i in full]))
            news.append(geomean([news[i] for i in full]))
            cv = [cs[i] for i in full]
            cs.append(geomean(cv) if all(c is not None for c in cv) else None)
        x = range(len(cols)); wdt = 0.36
        seen = set()
        once = lambda l: None if l in seen or seen.add(l) else l
        for i in x:
            for dx, val, col, lab in ((-wdt / 2 - 0.01, olds[i], OLD_C, "Old model (before eval_patch)"),
                                      (wdt / 2 + 0.01, news[i], NEW_C, "New model (eval_patch cost model)")):
                if val is None:
                    ax.text(i + dx, 0.5, "pending", rotation=90, ha="center", va="bottom", fontsize=6, color=TEXT_2)
                    continue
                ax.bar(i + dx, val, wdt, color=col, label=once(lab), edgecolor="white", linewidth=1)
                top = max(top, val)
            if olds[i] is not None and news[i] is not None:
                ax.annotate(f"+{news[i] - olds[i]:.1f} pp" if news[i] >= olds[i] else f"{news[i] - olds[i]:.1f} pp",
                            (i + wdt / 2 + 0.01, news[i]), xytext=(0, 3), textcoords="offset points",
                            ha="center", fontsize=7, color=TEXT_1)
            if cs[i] is not None:   # C (encryption only) for reference: thin tick across the pair
                ax.plot([i - wdt - 0.03, i + wdt + 0.03], [cs[i]] * 2, color=TEXT_1, linewidth=1, linestyle=":",
                        label=once("C (encryption only)"))
        ax.set_xticks(list(x), cols)
        ax.set_title(f"({'ab'[j]}) {conf}", loc="left", fontsize=9)
        ax.spines[["top", "right"]].set_visible(False)
        ax.yaxis.grid(True, color=GRID, linewidth=0.8); ax.set_axisbelow(True)
        if j == 0:
            ax.set_ylabel("Overhead vs unprotected (%)")
            handles, labels = ax.get_legend_handles_labels()
    for a in fig.axes:
        a.set_ylim(0, max(top * 1.12, 5))
    order = sorted(range(len(labels)), key=lambda i: ("Old" not in labels[i], "New" not in labels[i]))
    fig.legend([handles[i] for i in order], [labels[i] for i in order], loc="upper center", ncol=3,
               fontsize=8, frameon=False, bbox_to_anchor=(0.5, 0.995))

    # (c) why: what the new model charges, from the same runs' statistics, next to what the old model assumed
    ax = fig.add_subplot(gs[1, :]); ax.axis("off")
    ax.set_title("(c) What the new model charges, measured in the same runs (old model's assumption in the last column)",
                 loc="left", fontsize=9)
    f1 = lambda x, u="": "—" if x is None else f"{x:.1f}{u}"
    mech = [
        ("Crypto latency per CXL read (ns): host AES + blocking MAC verify + engine queueing",
         lambda p: f1(p["rd_crypto_ns"]), "40 (AES only, at the device)"),
        ("Crypto latency per CXL write (ns): encrypt + MAC_new before the write leaves the host",
         lambda p: f1(p["wr_crypto_ns"]), "40"),
        ("  of which queueing behind other blocks on the AES / MAC engines (ns per op)",
         lambda p: f1(p["engine_queue_ns"]), "0 (no engine)"),
        ("CXL write bursts done as ECC-chip compare-and-swap (DDR5 RMW, tCCD_L_WR 20 ns)",
         lambda p: f1(p["cas_pct"], " %"), "0 % (plain write)"),
        ("ECC-chip one-time-pad AES stall per burst (ns)", lambda p: f1(p["pad_stall_ns"], ""), "0 (pads free)"),
        ("MAC_old fetches per 1k instructions (256 KiB store only)",
         lambda p, v=None: f1(p["fetch_pki"]), "0 (never misses)"),
    ]
    hdr = ["Mechanism"] + [kl for _, kl in KERNELS] + ["Old model"]
    cell = []
    for name, fn, old in mech:
        row = [name]
        for k, _ in KERNELS:
            v = PAIRS[1][1] if "MAC_old fetches" in name else PAIRS[0][1]
            p = point(k, v)
            row.append(fn(p) if p else "pending")
        cell.append(row + [old])
    t = ax.table(cellText=cell, colLabels=hdr, loc="upper left", cellLoc="center",
                 colWidths=[0.46] + [0.08] * len(KERNELS) + [0.2])
    t.auto_set_font_size(False); t.set_fontsize(7.2); t.scale(1, 1.45)
    for (r, c), cl in t.get_celld().items():
        cl.set_edgecolor(GRID)
        if c == 0:
            cl.set_text_props(ha="left"); cl.PAD = 0.02
        if r == 0:
            cl.set_text_props(color=TEXT_2, weight="bold")
    note = ("Overhead = IPC_unprotected / IPC − 1, same kernel. gem5 FS, 1 O3 core, GAPBS scale 16 (100M-inst ROI) and STREAM "
            "(one 50.3M-inst iteration), 20M warmup, restored from per-kernel ROI checkpoints; pages interleaved local DDR5 / CXL. "
            "Both models on the same binary. Old model: InMem = a larger CXL message, AES 40 ns at the device memory controller, "
            "no MAC computation, MAC_old always available, writes are ordinary DRAM writes, pads free. "
            "New model (eval_patch, report Limitation 1): AES and MAC on the host side of each CXL channel (pipelined, "
            "40 ns + 10 ns verify before use), every CXL write is a MAC compare-and-swap in the ECC chip, ECC-chip pad AES "
            "throughput (1 block / 3.632 ns, 4 precomputed), and with a finite store a MAC_old miss reads the line first. "
            "Row (c) values are from the left configuration except the fetch row (right configuration).")
    fig.text(0.01, 0.005, note, fontsize=6.4, color=TEXT_2, wrap=True, va="bottom")
    fig.subplots_adjust(left=0.06, right=0.99, top=0.90, bottom=0.12)
    for ext in ("pdf", "png"):
        fig.savefig(OUT / f"inmem_old_vs_new_model.{ext}", dpi=170)
    plt.close(fig)

    md = ["| configuration | kernel | old model (%) | new model (%) | difference (pp) | C (%) |", "|---|---|---|---|---|---|"]
    for r in rows:
        f = lambda x: "pending" if x is None else f"{x:.2f}"
        d = "pending" if r["old_ovh"] is None or r["new_ovh"] is None else f"{r['new_ovh'] - r['old_ovh']:+.2f}"
        md.append(f"| {r['config']} | {r['kernel']} | {f(r['old_ovh'])} | {f(r['new_ovh'])} | {d} | {f(r['c_ovh'])} |")
    md += ["", "| mechanism | " + " | ".join(hdr[1:]) + " |", "|---" * len(hdr) + "|"]
    md += ["| " + " | ".join(c.strip() for c in row) + " |" for row in cell]
    (OUT / "inmem_old_vs_new_model.md").write_text("\n".join(md) + "\n")
    print(f"wrote {OUT}/inmem_old_vs_new_model.{{pdf,png,csv,md}}")


if __name__ == "__main__":
    OUT.mkdir(parents=True, exist_ok=True)
    if "--only-new" not in sys.argv:
        step17_19()
    rerun_check()
    contribution()
