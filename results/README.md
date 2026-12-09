# Results (Steps 17–21)

Tracked copies of the tables and figures produced by Steps 17, 19, 20 and 21. All IPCs come from the Step 21 rerun,
which used one gem5 binary (gem5 `be8d007` + `step_20_inmem_cost_model/patches/0001`–`0003`) and ROI checkpoints.
**To regenerate everything, follow [`step_21_eval_rerun/README.md`](../step_21_eval_rerun/README.md)**: build, run the
campaign, then `make_figures.py`, which writes to the git-ignored `artifacts/figures/`; copy the files here.

Overhead vs unprotected is `(IPC_B0 / IPC_variant − 1) × 100` (report §5.3), with B0 of the same kernel.

## Baselines (security schemes compared with InMem)

| ID | Scheme | gem5 variant(s) | How it is covered |
|---|---|---|---|
| B0 | Unprotected | `baseline` | measured |
| B1 | C: encryption only, 40 ns AES at every memory controller | `aes` | measured |
| B2 | C+I: encryption + per-line MAC fetched or written by a separate request | `aes_mac` | measured |
| B3 | C+I with the MAC in ECC bits (Intel TDX / Synergy) | `tdx_ci_v10` | = B1 at 0 ns verify; measured with +10 ns verify |
| B4 | SGX-MEE-style counter tree: 8 counters per line, 8-ary tree, on-chip root | `tree_b4`, `tree_b4_mac`, `tree_b4_m80` | simulated (`IntegrityTreeMemLink`) + analytical |
| B5 | Bonsai Merkle tree with split counters (64 per line) | — | analytical only |
| B6 | Morphable Counters shape: 128 counters per line, 128-ary, no counter morphing | `tree_b6`, `tree_b6_mac` | simulated + analytical |
| B7 | SecDDR (trusted logic in the ECC chip, one MAC per write) | — | stated: performance = InMem at 1 core |
| B8 | Toleo (trusted CXL device holding version numbers) | — | analytical |
| B9 | ShieldCXL (CXL-only sealed memory, no local DDR) | — | analytical |
| B10–B12 | CXL IDE, InvisiMem/ObfusMem, tree + InMem hybrid | — | not covered |

InMem variants: `inmem` (MAC_old always on chip, free), `inmem_low` = InMem(Resize) (MAC_old in the LLC, L3
−12.5 %), `inmem_mac*` (finite MAC_old store, old model), `inmem_cost*` (Step 20 cost model). The `*_mac` tree
variants add a 10 ns MAC check to every read. Details: Step 17 README (baselines and models), Step 19 README
(MAC_old store, simulated trees), Step 20 README (cost model).

## `section2_baselines/` (Step 17 scripts, Step 21 data)

| File | Content |
|---|---|
| `overheads.csv`, `overheads.md` | IPC and overhead vs B0 for every kernel × variant |
| `fig4_gapbs_overhead.pdf` | Fig 4: GAPBS (BC, PR, PR-SPMV) overhead per scheme, with the two cost-model InMem bars |
| `fig4_gapbs_overhead_with_tree_estimates.pdf` | Fig 4 with the analytical tree, Toleo and ShieldCXL estimates added |
| `like_for_like_trees.{csv,md,pdf,png}` | InMem vs the simulated SGX-style counter tree (B4): no check, check on all reads, and the CXL-only estimate |
| `tree_estimates.json`, `tree_estimates_details.json` | Analytical tree model (`step_17_section2_baselines/scripts/tree_model.py`) outputs and calibration inputs |
| `tree_capacity_scaling_model.csv`, `figC2_tree_capacity_scaling_model.pdf` | C2: tree overhead vs protected capacity (model) |
| `fig3_bw_latency_model.{csv,pdf}` | Analytical stand-in for Fig 3 (bandwidth vs loaded latency). It is not a simulation, because Step 12 needs KVM. |

## `mac_store/` (Step 19)

| File | Content |
|---|---|
| `stream_macstore.{csv,md,pdf,png}` | STREAM: IPC, overhead, store miss rate and MAC fetch cost per variant, incl. the old model, the cost model and the simulated trees (B4, B6) |
| `stream_analytic_estimates.json` | Analytical estimates plotted alongside the simulated STREAM bars |

## `inmem_cost_model/` (Step 20 model, Step 21 runs)

| File | Content |
|---|---|
| `inmem_old_vs_new_model.{csv,md,pdf,png}` | Old InMem model vs the `eval_patch` cost model: MAC_old in the LLC, the dedicated store, and what the new model charges |
| `rerun_vs_old.txt` | IPC of the rerun vs the earlier Step 17 and Step 19 runs (consistency check) |

## `step21_ipcs/`

| File | Content |
|---|---|
| `gapbs_ipc_results.csv` | Parsed gem5 stats for every Step 21 point (IPC, LLC, MAC traffic). `run_dir` paths point to the original machine. |
| `old_ipcs.csv` | IPCs from the Step 17 and Step 19 runs, kept because their run directories were deleted on 2026-12-01 |
