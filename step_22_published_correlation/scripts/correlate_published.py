#!/usr/bin/env python3
"""Step 22: correlate our models with published results by running our models AT THE PUBLISHED CONFIGURATIONS.

Step 21's compare_published.py puts our measured overheads next to published ones from different systems. This
script instead feeds each paper's own parameters (AES latency, DRAM read latency, tree shape, protected capacity,
footprint, metadata cache) into our calibrated models and checks how well they predict that paper's number.

  collect  (needs the gem5 run directories; writes the tracked CSV below)
      step_21_eval_rerun/artifacts/runs/<variant>_<kernel>  ->  results/published_correlation/gem5_aes_sweep.csv
  analyze  (default; tracked inputs only)
      results/section2_baselines/{overheads.csv,tree_estimates_details.json}, results/mac_store/stream_macstore.csv,
      results/published_correlation/gem5_aes_sweep.csv, step_21_eval_rerun/scripts/published_numbers.csv
      -> results/published_correlation/{aes_linearity,model_at_published_config}.{csv,md,png,pdf}

Model (per GAPBS kernel; calibration from Step 21 gem5 runs, see step_17 tree_model.py):
  kappa      = d(overhead_B1)/d(AES ns) * L_ours. Slope of B1 overhead vs AES latency from the gem5 sweep
               (0, 12.5, 17.8, 25, 40, 50 ns), times our 210 ns mean unloaded miss latency: the fraction of a
               relative read-latency increase that shows up as slowdown.
  latency    an extra D ns on every read on a system with read latency L costs kappa * D / L        (transferred)
  traffic    an extra metadata request per instruction costs c_req / CPI_B0                        (NOT transferred:
             measured on our 1-core system; the papers' 4-32 cores contend for bandwidth, see scope column)
  trees      uniform access over the footprint (tree_model.walk, 128 KiB metadata cache = all three papers'):
             p = counter-line miss prob, E = uncached tree levels per miss;
             point:  kappa * L_aes * p / L  + c_req * m p (1+E)(1+w)(1+wb) / CPI_B0     (levels fetched in
                     parallel, pad AES after the counter = IntegrityTreeMemLink semantics)
             upper:  + kappa * p * E                                                   (levels fetched serially)
  Published-system read latency L_pub = 17.8 ns / 18.6 % = 95.7 ns, from Toleo's "AES-XTS adds 18.6 % to read
  latency" with its 17.8 ns AES (so P04 calibrates L_pub and is not a test). Used for every DDR-based paper.
"""
import argparse
import csv
import json
import math
import re
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
RES = REPO / "results"
OUT = RES / "published_correlation"
RUNS = REPO / "step_21_eval_rerun/artifacts/runs"
sys.path.insert(0, str(REPO / "step_17_section2_baselines/scripts"))
import tree_model  # noqa: E402  (walk(): tree level caching with a 128 KiB metadata cache)

KERNELS = ["bc", "pr", "pr_spmv"]
KLAB = {"bc": "BC", "pr": "PR", "pr_spmv": "PR-SPMV", "stream": "STREAM"}
L_OURS = 210.0                    # our mean unloaded miss latency (150 local / 270 CXL)
L_PUB = 17.8 / 0.186              # 95.7 ns: Toleo Sec. 7.1 (18.6 % read-latency increase from a 17.8 ns AES)
AES = {"secddr": 12.5,            # 40 cycles @ 3.2 GHz (SecDDR Sec. IV)
       "toleo": 17.8,             # 40 cycles @ 2.25 GHz (Toleo Table 3)
       "shieldcxl": 13.75,        # 11-13 cycles @ 870 MHz = 12.6-14.9 ns (ShieldCXL Table 1 / Sec. 6.1), midpoint
       "morph": 12.5}             # Morphable Counters / Synergy: not stated; same 3.2 GHz USIMM setup -> SecDDR's
CAP = 16 * 2**30                  # SecDDR / Morphable Counters: 16 GB
FOOT = 4 * 2**30                  # GB-scale footprint: 25 % of capacity (our C2 convention); sensitivity 1-8 GiB
FOOT_RANGE = (1 * 2**30, 8 * 2**30)
SC64, M128 = (64, 64), (128, 128)  # SC-64 split-counter tree (SecDDR's 64-ary baseline), MorphCtr-128
TOLEO_LINK_NS = 2 * 95.0 + 15.0   # Toleo Table 3: CXL link each way + HMC access
TOLEO_VER_MISS = 0.02             # Toleo Sec. 1: 98 % version-cache hit rate (the paper's workloads)
SHIELD_CXL_NS = 80.0              # ShieldCXL Sec. 6.1: the CXL port adds 80 ns per access

# gem5 sweep: variant -> (AES ns, kind)
SWEEP = {"baseline": (0.0, "B1"), "aes_12p5": (12.5, "B1"), "aes_17p8": (17.8, "B1"), "aes_25": (25.0, "B1"),
         "aes": (40.0, "B1"), "tdx_ci_v10": (50.0, "B1"), "aes_mac_17p8": (17.8, "B2"), "aes_mac": (40.0, "B2"),
         "tree_b4_a12p5": (12.5, "B4"), "tree_b6_a12p5": (12.5, "B6"), "tree_b4": (40.0, "B4"),
         "tree_b6": (40.0, "B6")}


# --------------------------------------------------------------------------------------------- collect
def collect():
    rows = []
    for k in KERNELS + ["stream"]:
        for v, (ns, kind) in SWEEP.items():
            d = RUNS / f"{v}_{k}"
            if not ((d / "status.txt").exists() and (d / "status.txt").read_text().strip() == "0"):
                continue
            stats = (d / "stats.txt").read_text(errors="replace")
            ipc = re.search(r"^board\.processor\.switch\.core\.ipc\s+(\S+)", stats, re.M)
            if not ipc:
                continue
            r = dict(kernel=k, variant=v, kind=kind, aes_ns=ns, ipc=float(ipc.group(1)),
                     tree_r="", tree_stall_ns="")
            if kind in ("B4", "B6"):
                s = tree_model.sim_point(k, v)
                r.update(tree_r=round(s["r"], 5), tree_stall_ns=round(s["stall_ns"], 3))
            rows.append(r)
    OUT.mkdir(parents=True, exist_ok=True)
    with open(OUT / "gem5_aes_sweep.csv", "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0]))
        w.writeheader()
        w.writerows(rows)
    print(f"collect: {len(rows)} points -> {OUT / 'gem5_aes_sweep.csv'}")


# --------------------------------------------------------------------------------------------- analyze
def load():
    sweep = {}
    with open(OUT / "gem5_aes_sweep.csv") as f:
        for r in csv.DictReader(f):
            sweep[(r["kernel"], r["variant"])] = r
    ipc = {}
    with open(RES / "section2_baselines/overheads.csv") as f:
        for r in csv.DictReader(f):
            ipc[(r["kernel"], r["variant"])] = float(r["ipc"])
    details = json.loads((RES / "section2_baselines/tree_estimates_details.json").read_text())
    with open(REPO / "step_21_eval_rerun/scripts/published_numbers.csv") as f:
        pub = {r["id"]: r for r in csv.DictReader(f)}
    with open(RES / "validation/published_comparison.csv") as f:
        asis = list(csv.DictReader(f))
    return sweep, ipc, details, pub, asis


def linfit(xs, ys):
    n = len(xs)
    mx, my = sum(xs) / n, sum(ys) / n
    sxx = sum((x - mx) ** 2 for x in xs)
    b = sum((x - mx) * (y - my) for x, y in zip(xs, ys)) / sxx
    a = my - b * mx
    ss_res = sum((y - a - b * x) ** 2 for x, y in zip(xs, ys))
    ss_tot = sum((y - my) ** 2 for y in ys)
    return a, b, 1 - ss_res / ss_tot if ss_tot else 1.0


def aes_linearity(sweep):
    """B1 overhead vs AES latency per kernel; linear fit through the origin-free line; residuals."""
    rows, fits = [], {}
    for k in KERNELS + ["stream"]:
        b0 = sweep.get((k, "baseline"))
        pts = [(float(r["aes_ns"]), (float(b0["ipc"]) / float(r["ipc"]) - 1) * 100)
               for (kk, v), r in sweep.items() if kk == k and r["kind"] == "B1"] if b0 else []
        pts.sort()
        if len(pts) < 3:
            continue
        a, b, r2 = linfit(*zip(*pts))
        # the Step 21 "rescaled B1" assumed overhead proportional to AES latency (through 0, scaled from 40 ns)
        at40 = dict(pts).get(40.0)
        fits[k] = dict(intercept=a, slope=b, r2=r2, kappa=b / 100 * L_OURS, n=len(pts))
        for ns, ov in pts:
            rows.append(dict(kernel=KLAB[k], aes_ns=ns, overhead_pct=round(ov, 3),
                             fit_pct=round(a + b * ns, 3), residual_pp=round(ov - a - b * ns, 3),
                             step21_rescaled_pct=round(at40 * ns / 40.0, 3) if at40 else "",
                             rescale_error_pp=round(at40 * ns / 40.0 - ov, 3) if at40 else ""))
    return rows, fits


def tree_check(sweep, details):
    """Out-of-sample check of the tree latency rule used for P08-P14: predict the simulated tree cost at 12.5 ns
    from the 40 ns run alone (only the read stall, ~ L_miss * r, scales with the AES latency; metadata traffic does
    not) and compare with the simulated 12.5 ns point."""
    rows = []
    for k in KERNELS:
        cal = details[k]["calibration"]
        for t in ("b4", "b6"):
            keys = [(k, v) for v in ("aes", f"tree_{t}", "aes_12p5", f"tree_{t}_a12p5")]
            if not all(x in sweep for x in keys):
                continue
            a40, t40, a12, t12 = (sweep[x] for x in keys)
            m40 = (float(a40["ipc"]) / float(t40["ipc"]) - 1) * 100
            m12 = (float(a12["ipc"]) / float(t12["ipc"]) - 1) * 100
            st40, st12 = float(t40["tree_stall_ns"]), float(t12["tree_stall_ns"])
            pred = m40 - cal["eps_ns"] * st40 * (1 - 12.5 / 40) / cal["cpi_c"] * 100
            rows.append(dict(kernel=KLAB[k], tree=t.upper(), sim_40ns_pct=round(m40, 3), sim_12p5ns_pct=round(m12, 3),
                             predicted_12p5ns_pct=round(pred, 3), error_pp=round(pred - m12, 3),
                             reads_missing_metadata_40=float(t40["tree_r"]),
                             reads_missing_metadata_12p5=float(t12["tree_r"]),
                             stall_per_read_ns_40=st40, stall_per_read_ns_12p5=st12))
    return rows


def kernel_model(k, cal, fits, sweep):
    """Per-kernel inputs of the transfer model."""
    c = dict(cpi_b0=cal["cpi_b0"], m=cal["m"], w=cal["w"], c_req=cal["c_req"])
    c["kappa"] = fits[k]["kappa"] if k in fits else cal["eps_ns"] * L_OURS / cal["cpi_b0"]
    c["kappa_src"] = "gem5 AES sweep slope" if k in fits else "40 ns point only (eps_ns)"
    # metadata writebacks per fetch from this kernel's simulated tree_b4 (x = m(1+w) sum f (1+wb))
    return c


def tree_terms(c, wb, scheme, aes_ns, foot, cap=CAP, l_pub=L_PUB):
    p, e, depth = tree_model.walk(*scheme, foot, cap)
    lat = c["kappa"] * aes_ns * p / l_pub * 100
    traffic = c["c_req"] * c["m"] * p * (1 + e) * (1 + c["w"]) * (1 + wb) / c["cpi_b0"] * 100
    serial = c["kappa"] * p * e * 100
    return dict(p=p, E=e, depth=depth, lat=lat, traffic=traffic, serial=serial)


def vs(base_pct, extra_pct):
    """Overhead of (base + extra) relative to base, both given relative to B0, in %."""
    return ((1 + (base_pct + extra_pct) / 100) / (1 + base_pct / 100) - 1) * 100


def predict(sweep, ipc, details, fits):
    out = {}   # id -> dict(kernel -> (point, lo, hi)), plus meta
    ks = [k for k in KERNELS if k in details]
    mods = {k: kernel_model(k, details[k]["calibration"], fits, sweep) for k in ks}
    wbs = {}
    for k in ks:
        cal, b4 = details[k]["calibration"], details[k]["B4_sgx_mee"]
        wbs[k] = b4["extra_per_inst"] / (cal["m"] * (1 + cal["w"]) * sum(b4["fetches_per_access"])) - 1

    def C(k, ns, l=L_PUB):
        return mods[k]["kappa"] * ns / l * 100

    def mac_rel(k, ns):
        """B2 - B1 (relative to B0) at AES ns: measured in gem5 at that latency when available."""
        b0 = ipc[(k, "baseline")]
        tag = {17.8: ("aes_17p8", "aes_mac_17p8"), 40.0: ("aes", "aes_mac")}.get(ns)
        if tag and all((k, t) in sweep for t in tag):
            a, m = (float(sweep[(k, t)]["ipc"]) for t in tag)
            return (b0 / m - b0 / a) * 100, "gem5 @ %.1f ns" % ns
        return (b0 / ipc[(k, "aes_mac")] - b0 / ipc[(k, "aes")]) * 100, "gem5 @ 40 ns"

    def per_kernel(f):
        return {k: f(k) for k in ks}

    # P01 / P02: SecDDR-style integrity vs encrypt-only. No added latency or traffic at 1 core in our model; the
    # simulated InMem point is AES-independent, so it is used as is.
    inm = per_kernel(lambda k: ((ipc[(k, "aes")] / ipc[(k, "inmem")] - 1) * 100,) * 3)
    out["P01"] = out["P02"] = dict(vals=inm, how="simulated InMem vs B1 (no AES dependence)", scope="in")
    # P03: Intel TME is hardware with an undisclosed AES latency: not predictable. Report the exposed AES latency
    # our model needs for 2 %.
    implied = {k: 2.0 / 100 * L_PUB / mods[k]["kappa"] for k in ks}
    out["P03"] = dict(vals=per_kernel(lambda k: (C(k, AES["secddr"]),) * 3), scope="out",
                      how="B1 transferred at 12.5 ns AES, 95.7 ns read latency",
                      why="real hardware, AES latency not published; 2 %% needs <= %.1f-%.1f ns exposed AES in our model"
                          % (min(implied.values()), max(implied.values())))
    # P04 calibrates L_pub
    out["P04"] = dict(vals={"config": (AES["toleo"] / L_PUB * 100,) * 3}, scope="calib",
                      how="17.8 ns / L_pub", why="defines L_pub = 95.7 ns, not a test")
    # P05: Toleo CI = C at 17.8 ns on a 95.7 ns system + separate-MAC cost measured in gem5 at 17.8 ns
    def p05(k):
        mr, _ = mac_rel(k, 17.8)
        return (C(k, AES["toleo"]) + mr,) * 3
    out["P05"] = dict(vals=per_kernel(p05), scope="in",
                      how="kappa*17.8/95.7 + (B2-B1) measured in gem5 at 17.8 ns")
    # P06 / P07: separate MAC vs MAC in ECC: pure traffic; 4-core bandwidth contention is outside the model
    out["P06"] = out["P07"] = dict(vals=per_kernel(lambda k: (mac_rel(k, 40.0)[0],) * 3), scope="out",
                                   how="(B2-B1) at 1 core", why="needs multi-core bandwidth contention (not modelled)")

    # Trees at SecDDR's configuration (64-ary SC-64 baseline, 16 GB, 12.5 ns AES, 128 KB metadata cache)
    def tree_vs_c(k, scheme, aes_ns, foot=FOOT):
        t = tree_terms(mods[k], wbs[k], scheme, aes_ns, foot)
        c = C(k, aes_ns)
        point = vs(c, t["lat"] + t["traffic"])
        lo = min(vs(c, (q := tree_terms(mods[k], wbs[k], scheme, aes_ns, f))["lat"] + q["traffic"])
                 for f in FOOT_RANGE)
        hi = vs(c, t["lat"] + t["traffic"] + t["serial"])
        return point, min(lo, point), hi
    tr = per_kernel(lambda k: tree_vs_c(k, SC64, AES["secddr"]))
    tree_how = ("SC-64 tree at 16 GB, 4 GiB footprint, 12.5 ns AES, 95.7 ns latency; levels in parallel "
                "(band: 1-8 GiB footprint .. serial walk)")
    out["P08"] = dict(vals=tr, how=tree_how, scope="out",
                      why="published average includes non-memory-intensive workloads; ours are memory-intensive "
                          "(compare P09)")
    out["P09"] = dict(vals=tr, how=tree_how, scope="in")
    out["P10"] = dict(vals={"pr": tr["pr"]}, how=tree_how, scope="in")
    out["P11"] = dict(vals={"bc": tr["bc"]}, how=tree_how, scope="in")

    # P12 / P13: 64-ary SC-64 vs 128-ary at the same configuration: (1 + C + T64) / (1 + C + T128) - 1
    def arity(k):
        c = C(k, AES["morph"])
        res = []
        for foot, ser in ((FOOT, 0), (FOOT_RANGE[0], 0), (FOOT_RANGE[1], 0), (FOOT, 1)):
            t64 = tree_terms(mods[k], wbs[k], SC64, AES["morph"], foot)
            t128 = tree_terms(mods[k], wbs[k], M128, AES["morph"], foot)
            a = c + t64["lat"] + t64["traffic"] + ser * t64["serial"]
            b = c + t128["lat"] + t128["traffic"] + ser * t128["serial"]
            res.append(((1 + a / 100) / (1 + b / 100) - 1) * 100)
        return res[0], min(res), max(res)
    ar = per_kernel(arity)
    out["P12"] = dict(vals=ar, scope="in", how="SC-64 vs MorphCtr-128 tree, same config as P08 (no counter overflow)")
    out["P13"] = dict(vals=ar, scope="in", how="64-ary vs 128-ary tree, same config as P08")

    # P14: SC-64 (in-line MACs) vs non-secure: C + tree, relative to B0
    def p14(k):
        c = C(k, AES["morph"])
        vals = []
        for foot, ser in ((FOOT, 0), (FOOT_RANGE[0], 0), (FOOT_RANGE[1], 0), (FOOT, 1)):
            t = tree_terms(mods[k], wbs[k], SC64, AES["morph"], foot)
            vals.append(c + t["lat"] + t["traffic"] + ser * t["serial"])
        return vals[0], min(vals), max(vals)
    out["P14"] = dict(vals=per_kernel(p14), scope="in", how="C + SC-64 tree vs B0, Morphable config (16 GB, 128 KB)")

    # P15: Toleo freshness on top of CI: version fetched in parallel with data, exposed when it returns later
    def p15(k):
        ci = p05(k)[0]
        m = mods[k]
        lat = m["kappa"] * TOLEO_VER_MISS * max(0.0, TOLEO_LINK_NS - L_PUB) / L_PUB * 100
        traffic = m["c_req"] * m["m"] * TOLEO_VER_MISS * (1 + m["w"]) / m["cpi_b0"] * 100
        return (vs(ci, lat + traffic), vs(ci, traffic), vs(ci, lat + traffic))
    out["P15"] = dict(vals=per_kernel(p15), scope="in",
                      how="version miss 2 % (paper's hit rate), 205 ns version path vs 95.7 ns data")

    # P16: ShieldCXL, no cache: every access pays the CXL port; data AES at ShieldCXL's latency; dummy flits
    def p16(k):
        m = mods[k]
        mpki = m["m"] * 1000
        d = 0.980 if mpki < 10 else (0.959 if mpki < 40 else 0.960)
        lat = m["kappa"] * (AES["shieldcxl"] + SHIELD_CXL_NS) / L_PUB
        mac = m["c_req"] * m["m"] * (1 + m["w"]) / m["cpi_b0"]
        lo = ((1 + lat) / d - 1) * 100
        hi = ((1 + lat + mac) / d / 0.925 - 1) * 100
        return lo, lo, hi
    out["P16"] = dict(vals=per_kernel(p16), scope="in",
                      how="kappa*(13.75+80)/95.7, dummy-flit factor; band to Strict CPU + device MAC traffic")
    out["P17"] = dict(vals=per_kernel(lambda k: p16(k)), scope="out",
                      how="as P16 (HBM hit rate of the paper's workloads not published)",
                      why="needs the paper's HBM-cache hit rate; published value is for moderate-MPKI workloads")
    return out, mods, wbs


def stats(pairs):
    """pairs: (published_mid, predicted_mid). Pearson r, Spearman rho, MAE, median abs error."""
    n = len(pairs)
    if n < 3:
        return {}
    xs, ys = zip(*pairs)

    def pearson(a, b):
        ma, mb = sum(a) / n, sum(b) / n
        sa = math.sqrt(sum((x - ma) ** 2 for x in a))
        sb = math.sqrt(sum((y - mb) ** 2 for y in b))
        return sum((x - ma) * (y - mb) for x, y in zip(a, b)) / (sa * sb)

    def ranks(a):
        order = sorted(range(n), key=lambda i: a[i])
        r = [0.0] * n
        i = 0
        while i < n:
            j = i
            while j + 1 < n and a[order[j + 1]] == a[order[i]]:
                j += 1
            for t in range(i, j + 1):
                r[order[t]] = (i + j) / 2
            i = j + 1
        return r
    err = sorted(abs(y - x) for x, y in pairs)
    lx, ly = [math.log10(1 + x) for x in xs], [math.log10(1 + y) for y in ys]
    return dict(n=n, pearson=pearson(xs, ys), pearson_log=pearson(lx, ly), spearman=pearson(ranks(xs), ranks(ys)),
                mae=sum(err) / n, median_ae=err[n // 2] if n % 2 else (err[n // 2 - 1] + err[n // 2]) / 2)


def fmt(lo, hi):
    lo = 0.0 if abs(lo) < 0.05 else lo
    return f"{lo:.1f} %" if abs(hi - lo) < 0.05 else f"{lo:.1f}–{hi:.1f} %"


def analyze():
    sweep, ipc, details, pub, asis = load()
    lin_rows, fits = aes_linearity(sweep)
    OUT.mkdir(parents=True, exist_ok=True)
    with open(OUT / "aes_linearity.csv", "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(lin_rows[0]))
        w.writeheader()
        w.writerows(lin_rows)
    tchk = tree_check(sweep, details)
    if tchk:
        with open(OUT / "tree_aes_check.csv", "w", newline="") as f:
            w = csv.DictWriter(f, fieldnames=list(tchk[0]))
            w.writeheader()
            w.writerows(tchk)
    preds, mods, wbs = predict(sweep, ipc, details, fits)

    # one row per published number
    rows = []
    for pid in sorted(preds):
        p, d = pub[pid], preds[pid]
        pts = [v[0] for v in d["vals"].values()]
        los = [v[1] for v in d["vals"].values()]
        his = [v[2] for v in d["vals"].values()]
        plo, phi = float(p["pub_lo_pct"]), float(p["pub_hi_pct"])
        pmid, omid = (plo + phi) / 2, sum(pts) / len(pts)
        # as-is (Step 21, our system): the first metric listed for this ID
        a = next(r for r in asis if r["id"] == pid)
        alo, ahi = float(a["our_lo_pct"]), float(a["our_hi_pct"])
        band_hit = min(los) <= phi + 1e-9 and max(his) >= plo - 1e-9
        rows.append(dict(id=pid, comparison=p["comparison"], paper=p["paper"], pub_lo_pct=plo, pub_hi_pct=phi,
                         asis_metric=a["our_label"], asis_lo_pct=alo, asis_hi_pct=ahi,
                         model_point_lo_pct=round(min(pts), 3), model_point_hi_pct=round(max(pts), 3),
                         model_band_lo_pct=round(min(los), 3), model_band_hi_pct=round(max(his), 3),
                         model_mid_pct=round(omid, 3), pub_mid_pct=pmid,
                         error_pp=round(omid - pmid, 3), published_in_band="yes" if band_hit else "no",
                         per_kernel="; ".join(f"{KLAB.get(k, k)} {v[0]:.2f} [{v[1]:.2f}, {v[2]:.2f}]"
                                              for k, v in d["vals"].items()),
                         scope=d["scope"], model=d["how"], why_excluded=d.get("why", "")))
    with open(OUT / "model_at_published_config.csv", "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0]))
        w.writeheader()
        w.writerows(rows)

    inn = [r for r in rows if r["scope"] == "in"]
    st_model = stats([(r["pub_mid_pct"], r["model_mid_pct"]) for r in inn])
    st_asis = stats([(r["pub_mid_pct"], (r["asis_lo_pct"] + r["asis_hi_pct"]) / 2) for r in inn])
    # kappa each latency-dominated published number implies (ours is from 1 core): P05 (Toleo, 32 cores) after
    # removing the measured MAC term, P16 (ShieldCXL, 8 cores) after removing the dummy-flit factor
    mac17 = [v[0] - mods[k]["kappa"] * AES["toleo"] / L_PUB * 100 for k, v in preds["P05"]["vals"].items()]
    k05 = (18.0 - sum(mac17) / len(mac17)) / (AES["toleo"] / L_PUB * 100)
    k16 = [((1 + x / 100) * 0.96 - 1) / ((AES["shieldcxl"] + SHIELD_CXL_NS) / L_PUB) for x in (51.5, 112.8)]
    implied = {"P05 Toleo (32 cores)": [k05, k05], "P16 ShieldCXL (8 cores)": k16}
    summary = dict(model=st_model, as_is=st_asis, L_pub_ns=L_PUB, aes_ns=AES, implied_kappa=implied,
                   kappa={k: m["kappa"] for k, m in mods.items()},
                   kappa_src={k: m["kappa_src"] for k, m in mods.items()}, wb=wbs,
                   linearity={KLAB[k]: v for k, v in fits.items()},
                   in_band=sum(r["published_in_band"] == "yes" for r in inn), n_in=len(inn),
                   tree_check_max_abs_error_pp=max((abs(r["error_pp"]) for r in tchk), default=None))
    (OUT / "summary.json").write_text(json.dumps(summary, indent=1))
    write_md(rows, lin_rows, summary, tchk)
    plot(rows, lin_rows, fits, summary)
    print(json.dumps({k: summary[k] for k in ("model", "as_is", "in_band", "n_in", "kappa")}, indent=1))


def write_md(rows, lin_rows, s, tchk):
    m, a = s["model"], s["as_is"]
    md = ["# Our models at the published configurations", "",
          "Generated by `step_22_published_correlation/scripts/correlate_published.py`. Each published number "
          "(IDs as in `results/validation/published_comparison.md`) is predicted by our calibrated models with "
          "that paper's parameters: AES latency, read latency (95.7 ns), tree shape, 16 GB capacity, GB-scale "
          "footprint, 128 KB metadata cache. \"As-is\" is our own system (Step 21). All values are slowdowns, "
          "`(IPC_ref / IPC_x − 1) × 100`.", "",
          "## Agreement over the in-scope numbers", "",
          "| | n | Pearson r | Pearson r (log) | Spearman ρ | Mean abs. error | Median abs. error |",
          "|---|---|---|---|---|---|---|"]
    for lab, t in (("As-is: our system vs published", a), ("Model at published config vs published", m)):
        md.append(f"| {lab} | {t['n']} | {t['pearson']:.2f} | {t['pearson_log']:.2f} | {t['spearman']:.2f} | "
                  f"{t['mae']:.1f} pp | {t['median_ae']:.1f} pp |")
    md += ["", f"Published value inside the model's band: {s['in_band']} of {s['n_in']}.", "",
           "## Per published number", "",
           "| ID | Comparison | Paper | Published | As-is (our system) | Model, point | Model band | Error (mid) | Scope |",
           "|---|---|---|---|---|---|---|---|---|"]
    for r in rows:
        scope = {"in": "in", "out": "excluded", "calib": "calibration"}[r["scope"]]
        md.append(f"| {r['id']} | {r['comparison']} | {r['paper']} | {fmt(r['pub_lo_pct'], r['pub_hi_pct'])} | "
                  f"{fmt(r['asis_lo_pct'], r['asis_hi_pct'])} | "
                  f"{fmt(r['model_point_lo_pct'], r['model_point_hi_pct'])} | "
                  f"{fmt(r['model_band_lo_pct'], r['model_band_hi_pct'])} | {r['error_pp']:+.1f} pp | {scope} |")
    md += ["", "Model per number (and why excluded):", ""]
    md += [f"- **{r['id']}**: {r['model']}." + (f" Excluded: {r['why_excluded']}." if r["why_excluded"] else "")
           for r in rows]
    md += ["", "## Encryption cost vs AES latency (gem5, our system)", "",
           "B1 overhead vs B0 at 0, 12.5, 17.8, 25, 40 and 50 ns (50 ns = `tdx_ci_v10`, GAPBS only). "
           "Step 21's rescaled-B1 row assumed overhead ∝ AES latency (scaled from 40 ns).", "",
           "| Kernel | Points | Slope (%/ns) | Intercept (%) | R² | κ = slope × 210 ns / 100 |", "|---|---|---|---|---|---|"]
    for k, f in s["linearity"].items():
        md.append(f"| {k} | {f['n']} | {f['slope']:.3f} | {f['intercept']:.2f} | {f['r2']:.4f} | {f['kappa']:.2f} |")
    md += ["", "| Kernel | AES (ns) | Measured | Linear fit | Step 21 rescaled | Rescale error |", "|---|---|---|---|---|---|"]
    for r in lin_rows:
        rs = f"{r['step21_rescaled_pct']:.2f} %" if r["step21_rescaled_pct"] != "" else "–"
        re_ = f"{r['rescale_error_pp']:+.2f} pp" if r["rescale_error_pp"] != "" else "–"
        md.append(f"| {r['kernel']} | {r['aes_ns']:g} | {r['overhead_pct']:.2f} % | {r['fit_pct']:.2f} % | {rs} | {re_} |")
    if tchk:
        md += ["", "## Simulated trees at SecDDR's AES latency (gem5, our system, 6 MiB footprint)", "",
               "Tree cost vs B1 at the same AES latency. \"Predicted\" uses only the 40 ns run: the read stall "
               "(≈ AES latency × fraction of reads missing metadata) is scaled to 12.5 ns, the metadata traffic is "
               "kept. This is the rule the tree predictions above rely on.", "",
               "| Kernel | Tree | Sim. @ 40 ns | Sim. @ 12.5 ns | Predicted @ 12.5 ns | Error | Reads missing metadata (40 / 12.5) | Stall per read (40 / 12.5) |",
               "|---|---|---|---|---|---|---|---|"]
        for r in tchk:
            md.append(f"| {r['kernel']} | {r['tree']} | {r['sim_40ns_pct']:.2f} % | {r['sim_12p5ns_pct']:.2f} % | "
                      f"{r['predicted_12p5ns_pct']:.2f} % | {r['error_pp']:+.2f} pp | "
                      f"{r['reads_missing_metadata_40']:.3f} / {r['reads_missing_metadata_12p5']:.3f} | "
                      f"{r['stall_per_read_ns_40']:.2f} / {r['stall_per_read_ns_12p5']:.2f} ns |")
    md += ["", "## Inputs and assumptions", "",
           f"- Read latency of the published DDR systems: 17.8 ns / 18.6 % = {s['L_pub_ns']:.1f} ns (Toleo Sec. 7.1). "
           "Ours, 210 ns, is the unloaded mean; the papers' figure is presumably measured, so the transfer mixes the two.",
           "- AES: SecDDR 12.5 ns, Toleo 17.8 ns, ShieldCXL 13.75 ns (11–13 cycles at 870 MHz). Morphable Counters "
           "and Synergy do not state one; SecDDR's 12.5 ns is used (same 3.2 GHz USIMM-class setup).",
           "- κ (fraction of a relative read-latency increase that becomes slowdown) comes from our 1-core GAPBS runs: "
           + ", ".join(f"{KLAB[k]} {v:.2f}" for k, v in s["kappa"].items())
           + ". The published systems have 4–32 cores and more memory-level parallelism, so κ is likely lower there. "
           "The latency-dominated numbers our model over-predicts imply: "
           + "; ".join(f"{k} κ ≈ {lo:.2f}" + (f"–{hi:.2f}" if hi - lo > 0.005 else "")
                       for k, (lo, hi) in s["implied_kappa"].items()) + ".",
           "- Metadata traffic is charged at our measured 1-core cost per request (not transferred). Numbers that "
           "depend on multi-core bandwidth contention (P06, P07) are excluded.",
           "- Trees: uniform access over the footprint (step_17 `tree_model.walk`), 128 KB metadata cache, levels "
           "fetched in parallel (as `IntegrityTreeMemLink`); band = 1–8 GiB footprint up to a serial level walk. "
           "MorphCtr-128 counter overflow is not modelled.",
           "- Toleo: version-cache miss rate 2 % is the paper's own figure (98 % hit rate on its workloads).", ""]
    (OUT / "model_at_published_config.md").write_text("\n".join(md) + "\n")


def plot(rows, lin_rows, fits, s):
    import matplotlib
    matplotlib.use("Agg")
    matplotlib.rcParams["svg.hashsalt"] = "inmem"
    import matplotlib.pyplot as plt
    ASIS, MODEL, INK, INK2, GRID = "#9aa5b1", "#257de0", "#191919", "#666666", "#e6e6e6"
    fig, (ax, ax2) = plt.subplots(1, 2, figsize=(12.5, 5.4), gridspec_kw=dict(width_ratios=[1.25, 1]))
    inn = [r for r in rows if r["scope"] == "in"]
    FLOOR, lim = 0.3, 250.0                       # log axes; values below FLOOR (e.g. 0.0 %) are drawn at FLOOR
    cl = lambda v: max(FLOOR, v)
    xs_ = [FLOOR * 1.05 ** i for i in range(200) if FLOOR * 1.05 ** i <= lim]
    ax.plot([FLOOR, lim], [FLOOR, lim], color=INK2, lw=0.8, ls="--", zorder=0)
    ax.fill_between(xs_, [cl(min(x * 0.75, x - 1)) for x in xs_], [max(x * 1.25, x + 1) for x in xs_], color=GRID,
                    alpha=0.7, lw=0, zorder=0, label="within ±25 % or ±1 pp")
    offs = {"P01": (5, -9), "P02": (5, 3), "P12": (5, -9), "P13": (5, 3), "P15": (-24, 3)}
    for r in inn:
        x = cl(r["pub_mid_pct"])
        xerr = [[x - cl(r["pub_lo_pct"])], [cl(r["pub_hi_pct"]) - x]]
        ya = cl((r["asis_lo_pct"] + r["asis_hi_pct"]) / 2)
        ax.errorbar(x, ya, xerr=xerr, yerr=[[ya - cl(r["asis_lo_pct"])], [cl(r["asis_hi_pct"]) - ya]], fmt="o",
                    color=ASIS, ms=5, mfc="white", lw=1, capsize=0, zorder=2)
        y = cl(r["model_mid_pct"])
        ax.errorbar(x, y, xerr=xerr, yerr=[[y - cl(r["model_band_lo_pct"])], [cl(r["model_band_hi_pct"]) - y]],
                    fmt="o", color=MODEL, ms=6, mec="white", mew=1, lw=1.2, capsize=0, zorder=3)
        ax.annotate(r["id"], (x, y), textcoords="offset points", xytext=offs.get(r["id"], (5, 4)), fontsize=7,
                    color=INK)
    ax.errorbar([], [], fmt="o", color=ASIS, mfc="white", label="as-is: our system (Step 21)")
    ax.errorbar([], [], fmt="o", color=MODEL, label="our model at the published config\n(vertical bar = model band)")
    ax.set_xscale("log")
    ax.set_yscale("log")
    ticks = [0.3, 1, 3, 10, 30, 100]
    for setter in (ax.set_xticks, ax.set_yticks):
        setter(ticks, ["≤0.3"] + [f"{t:g}" for t in ticks[1:]])
    ax.minorticks_off()
    ax.set_xlim(FLOOR * 0.8, lim)
    ax.set_ylim(FLOOR * 0.8, lim)
    ax.set_xlabel("published slowdown (%, log)", color=INK2, fontsize=9)
    ax.set_ylabel("ours (%, log)", color=INK2, fontsize=9)
    m, a = s["model"], s["as_is"]
    ax.set_title(f"Published vs ours, {m['n']} in-scope numbers\n"
                 f"model at published config: r(log) = {m['pearson_log']:.2f}, median error {m['median_ae']:.1f} pp\n"
                 f"as-is (our system): r(log) = {a['pearson_log']:.2f}, median error {a['median_ae']:.1f} pp",
                 fontsize=9, color=INK, loc="left")
    ax.legend(fontsize=7.5, frameon=False, loc="upper left")
    for sp in ("top", "right"):
        ax.spines[sp].set_visible(False)
    ax.grid(color=GRID, lw=0.6)
    ax.set_axisbelow(True)

    cols = {"BC": "#257de0", "PR": "#f47230", "PR-SPMV": "#2a9d5c", "STREAM": "#8b5cf6"}
    for k, f in s["linearity"].items():
        pts = [(r["aes_ns"], r["overhead_pct"]) for r in lin_rows if r["kernel"] == k]
        xs, ys = zip(*pts)
        ax2.plot(xs, ys, "o", color=cols[k], ms=5, mec="white", mew=1)
        ax2.plot([0, 52], [f["intercept"], f["intercept"] + 52 * f["slope"]], color=cols[k], lw=1.4,
                 label=f"{k}: {f['slope']:.3f} %/ns, R² {f['r2']:.3f}")
    for ns, lab in ((12.5, "SecDDR"), (17.8, "Toleo"), (40, "ours")):
        ax2.axvline(ns, color=GRID, lw=1, zorder=0)
        ax2.text(ns, 0.5, f" {lab}", rotation=90, fontsize=7, color=INK2, va="bottom", ha="left")
    ax2.set_xlabel("AES latency on every miss (ns)", color=INK2, fontsize=9)
    ax2.set_ylabel("B1 slowdown vs B0 (%)", color=INK2, fontsize=9)
    ax2.set_title("gem5, our system:\nencryption cost is linear in AES latency\n", fontsize=9.5, color=INK, loc="left")
    ax2.legend(fontsize=7.5, frameon=False, loc="upper left")
    for sp in ("top", "right"):
        ax2.spines[sp].set_visible(False)
    ax2.grid(color=GRID, lw=0.6)
    ax2.set_axisbelow(True)
    fig.tight_layout()
    fig.savefig(OUT / "model_at_published_config.pdf", metadata={"CreationDate": None})
    fig.savefig(OUT / "model_at_published_config.png", dpi=150)
    plt.close(fig)


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("cmd", nargs="?", default="analyze", choices=["collect", "analyze"])
    if ap.parse_args().cmd == "collect":
        collect()
    else:
        analyze()
