# Step 17 — Section 2 baselines (B0–B12) of the evaluation plan (first pass)

Goal: in ~12 h of wall time (2026-12-01, 01:30 → ~13:30 CST) produce Fig 3/4-style results that add the
Section 2 baselines (security schemes B0–B12, defined in the table below) to the InMem report's comparison,
without KVM, on the shared 30 GB server.

**Status:** done and superseded. Every point of this step was rerun in Step 21 on one binary and one method, and the
original run directories were deleted; their IPCs are in `results/step21_ipcs/old_ipcs.csv`. **To reproduce the
results, follow [`step_21_eval_rerun/README.md`](../step_21_eval_rerun/README.md)**, which uses this step's figure
scripts (`scripts/make_figures.py`, `tree_model.py`, `fig3_model.py`). This README documents how the first pass
was run and the analytical models.

* Chronological notes / decisions: [`JOURNAL.md`](JOURNAL.md)
* Figures + tables: [`results/section2_baselines/`](../results/README.md) (generated in
  `artifacts/figures/section2_baselines/`)
* While the driver ran: status in `artifacts/STATUS.md`, event log `artifacts/logs/driver.log`, per-point logs
  `artifacts/logs/runner_<kernel>_<variant>.log` (generated, not tracked).

## How the first pass was run

From the repository root (the driver finds the repo from its own location):

```sh
tmux new-session -d -s step17 "$PWD/step_17_section2_baselines/scripts/driver.sh"
cat step_17_section2_baselines/artifacts/STATUS.md
```

The driver skips every finished point, moves any half-finished point (e.g. killed by a reboot)
to `artifacts/attempts/` (renamed, never deleted) and reruns it, then continues down `scripts/queue.txt`.
A lock file prevents two drivers running at once. `REBOOT_AT="YYYY-MM-DD HH:MM"` sets a planned reboot time
(the default guard only applied before 2026-12-01 07:45). It used `gem5/build/X86/gem5.opt`, built from gem5 `be8d007`
before any of the Step 20 patches existed (the patches leave these variants' timing unchanged).

Tables/figures were regenerated after every point with `scripts/make_figures.py`. It needs matplotlib and
re-executes itself under `tools/venv/bin/python` if the calling Python lacks it (venv setup: Step 21 README).

## What runs (gem5, one point at a time, ~55 min each)

`scripts/queue.txt`, processed top to bottom (edit it to reorder; finished points are always skipped):

| # | kernel | variant | why |
|---|---|---|---|
| 1 | pr_spmv | baseline | reproducibility check of our gem5 build vs the Nov-3 Fig 4 reproduction (gem5 is deterministic) |
| 2 | pr_spmv | tdx_ci_v10 | **B3** sensitivity: TDX/Synergy-style C+I (MAC in ECC bits) with +10 ns MAC verify |
| 3–6 | bc | baseline, aes, inmem, aes_mac | Fig 4 BC group (B0, B1, InMem, B2) |
| 7–10 | pr | baseline, aes, inmem, aes_mac | Fig 4 PR group |
| 11–14 | bc/pr | inmem_low, tdx_ci_v10 | remaining Fig 4 bars |

Every point: Step 16 runner (`step_16_gapbs_interleave_ipc/scripts/run_gapbs_ipc_variants.sh`), GAPBS scale 16,
1 core, `numactl --interleave=0,1`, MESI three-level, L3 2 MiB/16-way (1792 KiB/14 for inmem_low),
20M-instruction ROI warmup + 100M ROI cap, restored from the post-boot checkpoint with the README §9 no-KVM flags
(`--small-memory --fastforward-cpu timing --mmap-noreserve --prebuilt-benchmark`). Identical to the existing
Fig 4 reproduction so old and new points can share a figure.

Read-only inputs owned by ssw969 (never written): `/home/ssw969/InMem/ckpt_nowarmup`,
`/home/ssw969/InMem/prebuilt/gapbs_<kernel>_roi`, `/home/ssw969/.cache/gem5/*` (reached through symlinks in
`artifacts/gem5_resources/`).

## Section 2 baselines: how each one is covered

Status is as of the Step 21 rerun (2026-12-02).

| ID | Baseline | How it appears in the results | Status |
|---|---|---|---|
| B0 | Unprotected | measured (normalisation point) | measured, all kernels |
| B1 | C (encryption only, 40 ns AES at every memory controller) | measured | measured, all kernels |
| B2 | C+I, separate MAC request (`IntegrityMemLink`) | measured | measured, all kernels |
| **B3** | C+I, MAC in ECC bits (TDX/Synergy) | **= B1 at 0 ns verify latency** (no extra request, no extra slot — the defensible main configuration, matching Toleo's simulator and the InMem report's model); **measured +10 ns sensitivity** (`tdx_ci_v10`, AES 50 ns) | measured, all kernels |
| **B4** | SGX MEE counter tree | **simulated** (Step 21, `IntegrityTreeMemLink`) and analytical (`scripts/tree_model.py`) | simulated, all kernels; also in C2 plot (model) |
| **B5** | Bonsai Merkle tree + split counters | analytical estimate | Fig 4 (model) + C2 plot |
| **B6** | Morphable Counters | simulated (`tree_b6`, 128 counters/line, 128-ary, no morphing) and analytical | simulated, all kernels; model in Fig 4 + C2 plot |
| **B7** | SecDDR | **performance = InMem** at 1 core: same datapath minus the MAC_old field; the link is unsaturated (measured InMem vs C: 0.005 %), so the extra slot is free. B7's difference is security (plan §7), not IPC | stated; no run |
| **B8** | Toleo | **analytical estimate** (`scripts/tree_model.py`, `estimate_toleo`): parameters from the Toleo paper (Table 3: 95 ns CXL IDE link, 15 ns HMC, 256-entry TLB version extension), calibrated on our measured points; bar = C + version traffic (MAC cached), whisker = B2 + version traffic + exposed version latency | in Fig 4 (model) + C2 plot |
| B10, B12 | CXL IDE, hybrid | not covered in this pass (P1) | — |
| **B9** | ShieldCXL | **analytical estimate** (`estimate_shieldcxl`), parameters from the paper (Choi et al., "ShieldCXL: A Practical Obliviousness Support with Sealed CXL Memory", ACM TACO 22(1), 2025, doi:10.1145/3703354): CXL-only memory (our local half moved behind the link, +60 ns average per miss), flexible-dummy factor 0.959 (high MPKI), device-side MAC; two bars: no DRAM cache, and + 256 MB HBM cache | in Fig 4 (model) + C2 plot |
| B11 | InvisiMem/ObfusMem | qualitative only (P2) | — |

B5 is modelled only; the B6 model bars on GAPBS predate its simulation (`tree_b6`, 2026-12-02). Originally all three were
modelled: no gem5 tree model exists (searched; the morphcounters USIMM code is a
different, trace-driven simulator and carries no license), so `IntegrityTreeMemLink` was written (patch 0003). See JOURNAL.md.

## Outputs (`results/section2_baselines/`)

| File | Content |
|---|---|
| `fig4_gapbs_overhead.pdf` | Report Fig 4 style, **measured bars only**: C, B3(+10 ns), C+I, InMem, InMem(Resize) per kernel + GeoMean (GeoMean only over kernels with every bar measured) |
| `fig4_gapbs_overhead_with_tree_estimates.pdf` | same + hatched **analytical** B4/B5/B6 bars (bar = read stall on metadata misses; whisker = + metadata traffic) |
| `figC2_tree_capacity_scaling_model.pdf` | claim C2: analytical tree overhead vs protected capacity (16 GiB–4 TiB) vs measured InMem (flat) |
| `fig3_bw_latency_model.pdf` | **analytical** stand-in for report Fig 3 (see below) |
| `overheads.csv` / `overheads.md` | every measured point: IPC, overhead vs same-kernel B0, data source (Step 21 rerun in `results/`; the Nov-3 reproduction or Step 17 when run standalone) |
| `tree_estimates*.json`, `tree_capacity_scaling_model.csv` | model outputs + full calibration inputs |

Overhead definition (report §5.3): `(IPC_B0 / IPC_variant − 1) × 100`, B0 of the same kernel.

## Fig 3 (bandwidth vs loaded latency) cannot be simulated on this host

Fig 3 comes from Step 12 (`x86_two_tier_dma_bwlat.py`), which hard-requires KVM (`kvm_required=True`, KVM boot,
no checkpoint support). `/dev/kvm` exists here but is `root:kvm 0660` with an ACL only for `gdm`; the `kvm` group
is empty, so this account cannot open it. Without KVM every Step 12 point would need its own ~9 h boot, and no
Step 12 output from the original authors exists on this machine. **Ask an admin to add the account to the `kvm`
group**; that also cuts Fig 4 points from ~55 to ~15–20 min. Until then `fig3_bw_latency_model.pdf` is an
explicitly labelled analytical capacity/queueing model (`scripts/fig3_model.py`), not a simulation.

## Analytical tree model (B4/B5/B6) — assumptions

Full derivation in the docstring of `scripts/tree_model.py`. Summary:
* **Recalibrated 2026-12-02** on the simulated trees (`IntegrityTreeMemLink`, Step 21 runs: B4 on BC, PR, PR-SPMV and
  STREAM; B4 with an 80 ns miss latency and B6 on STREAM).
* Bar = latency: `eps * L_miss * r`. `eps` (CPI per ns on every miss) comes from the encryption-only run, `L_miss` =
  40 ns is an input shared with the simulator, `r` = fraction of reads that need a metadata fetch.
  Whisker = bar + metadata traffic at B2's per-request cost.
* Test of the latency rule (`eps` x simulated mean stall vs simulated overhead): within 1.9 pp on all six points.
* Miss rates: GAPBS uses each kernel's own simulated B4 fetch curve (the B4 bar is in-sample for `r`); STREAM uses its
  access pattern (bar: B4 31.4 % vs 31.0 % simulated, B6 28.1 % vs 28.2 %). B5/B6 on GAPBS are extrapolated; B6 was later simulated (see Like-for-like trees).
* **Failed blind test:** applying BC's miss curve to PR / PR-SPMV before simulating them predicted 38.8–41.8 % /
  42.2–45.6 %; the simulations gave 27.0 % / 29.5 %. Reads that miss: BC 71 %, PR 18 %, PR-SPMV 16 %. Do not
  transfer a miss rate between kernels.
* Scheme structure: B4 8 counters/line + 8-ary tree; B5 64 split counters/line + 8-ary hash tree; B6 128
  counters/line + 128-ary tree. MAC in ECC for all trees. Root on chip. 128 KiB metadata cache in total.
* Capacity sweep: footprint = 25 % of capacity, uniform-random access, so nearly every counter line misses. That is far more
  pessimistic than the simulated kernels (16–71 %). Levels are fetched in parallel; the dotted curve is the
  one-level-at-a-time bound, which was not simulated. Under parallel fetch the trees grow little with capacity.

### Like-for-like trees (`like_for_like_trees.{csv,md,pdf,png}`)

The plain simulated trees never charge a data-MAC check, while InMem does. `tree_b4_mac` / `tree_b6_mac` (simulated 2026-12-02,
all four workloads) add 10 ns to every read, local and CXL, exactly as B3 does: 50 ns instead of 40 ns in the memory
controllers. This also covers metadata reads, i.e. the node MAC. B6 was also run without the check on GAPBS.

| GeoMean, 4 workloads | no check | + check, all reads | CXL-only tree + check on CXL reads (estimate) |
|---|---|---|---|
| SGX-style (B4) | 31.8 % | 38.0 % | 30.8 % |
| Morphable-shaped (B6, no counter overflow) | 24.6 % | 30.7 % | 27.4 % |

InMem: 31.4 % (MAC in LLC), 27.5 % (256 KiB store). The checked trees protect more than InMem (local + CXL); the last column matches
InMem's scope but is an estimate (assumptions in `like_for_like()`), and on-chip storage is not equalised.

- The earlier estimate of "+ check, all reads" for B4 was within 0.8 pp of the simulation (45.6/32.6/36.6/38.0 vs 45.7/32.6/35.8/38.5 %).
- The earlier B6 model on GAPBS, made from B4 only, gave 22.6-27.0 / 22.8-23.4 / 24.8-25.4 %; simulated 22.7 / 22.9 / 24.9 %.

The C2 plot also has B4 at PR-SPMV's simulated miss rate (dash-dot), flat with capacity and optimistic.

## Analytical Toleo model (B8) — assumptions

Docstring of `scripts/tree_model.py` has the derivation. Toleo keeps data + MAC in ordinary memory (MAC cached on
chip) and only 27-bit stealth versions on a trusted device behind CXL IDE; no tree. Version miss probability from
our footprint with the paper's 256-entry TLB extension (uniform access → p = 0.83 at 6 MiB; the paper reports 98 %
hits on its workloads, so ours is pessimistic). Exposed latency: version round trip 2×95+15 = 205 ns vs data
150/270 ns (local/CXL) → 27.5 ns average when it returns after the data. Result at scale 16: BC 25.0–40.8 %,
PR-SPMV 27.3–44.4 % (C: 22.6 / 24.8 %). Flat in capacity (C2 plot), as expected without a tree.
Not a substitute for Toleo's own simulator (Sniper; unbuilt here, needs a micromamba install).

## Analytical ShieldCXL model (B9) — assumptions

Source: Choi et al., ACM TACO 22(1), 2025, doi:10.1145/3703354. ShieldCXL removes local DDR: all memory is
in a FIPS 140-3 sealed CXL device; whole flits (header included) are encrypted with CXL IDE, data is encrypted at
the CPU (= our C), the data MAC is kept and checked inside the device, and there is no tree. Applied to our system
(pages interleaved 50/50 local/CXL), the local half moves behind the link: +120 ns RTT (our CXL model, not the
paper's 80 ns port delay) on half the misses. Paper factors used: flexible dummy flits 0.959 of no-dummy (high
MPKI, Fig 12); verify-before-use "Strict CPU" 0.925 (no cache) / 0.955 (HBM cache) of skid mode (Sec. 6.6).
Bar = skid mode, device MAC free; whisker = Strict CPU + one extra DRAM access per device MAC (B2-calibrated).
HBM variant: 256 MB in-package DRAM cache, uniform hit rate min(1, 256 MiB / footprint) — it holds the whole
6 MiB scale-16 footprint, so it removes the CXL penalty here, but that cache is extra on-package hardware the
other schemes do not get, and its benefit vanishes at large footprints (C2 plot). Result at scale 16: no cache
BC 63–80 %, PR-SPMV 69–86 %; with HBM cache BC 28–37 %, PR-SPMV 30–39 %. Cross-check: paper Fig 10 shows
ShieldCXL without a cache at ~0.5–0.65× unsecure DDR for high-MPKI workloads (≈ 54–100 % overhead).

## ROI checkpoints (faster non-KVM points) — `scripts/roi_ckpt_driver.sh`

Each non-KVM point spends ~42 of ~51 min fast-forwarding from the post-boot checkpoint to the ROI on the timing
CPU (bc baseline: 3047 s wall, 190 s measured ROI, ~360 s O3 warmup). The guest state at "ROI begins" is the same
for every variant of a kernel, so `scripts/x86_gapbs_roi_ckpt.py` (a patched copy of the Step 16 config; the
original is untouched) can save it once per kernel (`--roi-checkpoint-save`) and restore it for every point
(`--roi-checkpoint-restore`: restore → switch to O3 one tick later → stats reset → 20M warmup → measured ROI,
i.e. exactly the Step 16 ROI handler). Expected ~10–12 min per point.

`roi_ckpt_driver.sh` runs in tmux `roickpt`. It blocks on the main driver's lock, so it starts only after the
main queue has finished (and the main driver cannot be started while it runs). Order: BC checkpoint →
validation (bc baseline + bc aes restored from it, compared with the full-flow IPC in
`artifacts/roi_ckpt_validation.txt`) → PR and PR-SPMV checkpoints → points listed in `scripts/roi_queue.txt`
(empty for now). Outputs: `artifacts/roi_checkpoints/<kernel>/`, `artifacts/roi_ckpt_runs/`,
`artifacts/runs_roickpt/` (kept out of the figures until validated). Status: `artifacts/ROI_CKPT_STATUS.md`.
Known methodological difference: Ruby caches are flushed into the checkpoint and re-warmed from its recorded
trace on restore instead of staying continuously warm; the 20M-instruction warmup should absorb this — the
validation step measures it.

Resume after a reboot (after restarting the main driver, or instead of it once its queue is done), from the repo root:
`tmux new-session -d -s roickpt "$PWD/step_17_section2_baselines/scripts/roi_ckpt_driver.sh"`

## Safety guards (driver.sh)

* One gem5 at a time: each checkpoint-restore point peaks at ~19 GB RSS (ssw969 watchdog log) on a 30 GB host.
* Start a point only with MemAvailable ≥ 21 GB and /home free ≥ 5 GB; otherwise wait (up to 90 min) and recheck.
* While running: kill the point if MemAvailable < 2 GB or /home free < 2 GB; move it aside; wait for headroom;
  retry (≤ 3 attempts per point per driver run).
* Hang guard: 110 min timeout per point (normal 55 min) — catches the Ruby-warmup deadlock style hang.
* Reboot guard: no point is started unless it is expected to finish 5 min before 07:45.
* Runs inside tmux (`step17`): survives SSH/VS Code disconnects (systemd `KillUserProcesses` is off here).

## Changes made outside this directory

* `step_16_gapbs_interleave_ipc/scripts/x86_gapbs_interleave_ipc.py`: added variant `tdx_ci_v10` (B3 +10 ns).
  Existing variants unchanged.
* `tools/venv` (not tracked): Python venv with matplotlib and numpy for the figures; setup in the Step 21 README.
* `artifacts/figures/section2_baselines/` (not tracked): generated outputs; tracked copies in `results/`.

Inputs read outside the repository (read-only, owned by ssw969, readable by the `lab` group): the post-boot
checkpoint, the GAPBS ROI binaries and the gem5 resources listed above. Files written outside the repository
during this work: none by the runs (TMPDIR, GEM5_RESOURCE_DIR, MPLCONFIGDIR all point inside the repo), except
tmux's own control socket `/tmp/tmux-<uid>/default`.
