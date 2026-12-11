# Step 22: correlate our models with published results

Step 21 (`compare_published.py`) put our measured overheads next to 17 published numbers. Those came from different
systems, and the gaps were explained in words. This step tests those explanations. It runs our calibrated models
**with each paper's own configuration** and checks whether they predict the paper's number. It also adds gem5 points
at the published AES latencies, to test the scaling rule the models depend on.

## What it does

1. **gem5 AES sweep:** 21 points, on the Step 21 system, checkpoints and guards, listed in `scripts/jobs.txt`.
   - B1 at 12.5, 17.8 and 25 ns AES, on BC, PR, PR-SPMV and STREAM. With the existing 0, 40 and 50 ns points
     (`baseline`, `aes`, `tdx_ci_v10`), this tests whether encryption cost is linear in AES latency.
   - B2 (separate MAC request) at 17.8 ns, Toleo's AES latency, on the three GAPBS kernels.
   - Simulated B4 and B6 trees at 12.5 ns, SecDDR's AES latency, with the pad after a counter miss also 12.5 ns.
   - Variants: `aes_12p5`, `aes_17p8`, `aes_25` and `aes_mac_17p8` in
     `step_20_inmem_cost_model/scripts/x86_inmem_eval.py`; `tree_b4_a12p5` and `tree_b6_a12p5` in
     `step_19_mac_store/scripts/x86_gapbs_macstore.py`.
2. **Transfer model** (`scripts/correlate_published.py`): predicts each published number from each paper's
   parameters.

   | Parameter | Value used |
   |---|---|
   | AES latency | SecDDR 12.5 ns, Toleo 17.8 ns, ShieldCXL 13.75 ns. Morphable Counters and Synergy don't state one, so SecDDR's 12.5 ns is used. |
   | Read latency of the published DDR systems | 95.7 ns. Toleo says its 17.8 ns AES adds 18.6 % to read latency. |
   | Trees | 16 GB protected; GB-scale footprint, 4 GiB with a 1–8 GiB band; 128 KB metadata cache, as in all three papers. SC-64 for SecDDR's 64-ary baseline; MorphCtr-128. |
   | Toleo | Version-cache hit rate 98 % (the paper's) and the paper's link latencies. |
   | ShieldCXL | 80 ns CXL port, dummy-flit and Strict-mode factors. |

   It uses only three numbers from our own system, all per kernel:
   - **κ**, the slope of the gem5 AES sweep. It is the fraction of a relative read-latency increase that turns into
     slowdown.
   - The measured cost of one extra metadata request.
   - The measured separate-MAC cost.
3. **Agreement statistics** for the in-scope numbers, for the model at each paper's configuration and for our system
   as-is (Step 21): Pearson r (linear and log), Spearman ρ, mean and median absolute error, and how many published
   values fall inside the model's band.

Excluded from the statistics, with the reason recorded in the output:

- P03: Intel TME is real hardware and its AES latency isn't published. The output gives the exposed AES latency our
  model would need to reach 2 %.
- P04: it sets the 95.7 ns read latency, so it can't also test the model.
- P06 and P07: they depend on 4-core bandwidth contention, which isn't modelled.
- P08: its average includes workloads that aren't memory-intensive; P09 is the memory-intensive version.
- P17: it needs the paper's HBM-cache hit rate.

## How to rerun

From the repo root:

```sh
# gem5 points (63 min on 2026-12-10, at most 5 in parallel; the guards are as in Step 21). Restarting skips finished points.
tmux new-session -d -s pubcorr "JOBS=$PWD/step_22_published_correlation/scripts/jobs.txt \
  STATUS=$PWD/step_22_published_correlation/artifacts/STATUS.md $PWD/step_21_eval_rerun/scripts/campaign.sh"
tools/venv/bin/python step_22_published_correlation/scripts/correlate_published.py collect   # runs -> tracked CSV
tools/venv/bin/python step_22_published_correlation/scripts/correlate_published.py           # analysis only
```

- `analyze` reads tracked files only:
  - `results/section2_baselines/` and `results/validation/`
  - `results/published_correlation/gem5_aes_sweep.csv`
  - `step_21_eval_rerun/scripts/published_numbers.csv`
- `collect` needs the run directories in `step_21_eval_rerun/artifacts/runs/`.
- `campaign.sh` reads `JOBS` and `STATUS` from the environment; without them it runs the Step 21 list as before.

## Outputs (`results/published_correlation/`)

| File | Contents |
|---|---|
| `model_at_published_config.md` / `.csv` | Per published number: the published value, ours as-is, the model's point and band, the error, the scope, and how it was computed. Then the agreement statistics and the AES-sweep table. |
| `model_at_published_config.{pdf,png}` | Left: published vs ours, as-is (grey) and model (blue), with a y = x line. Right: B1 overhead vs AES latency with linear fits. |
| `aes_linearity.csv` | Every B1 sweep point, the fit, and the error of Step 21's "rescaled B1" estimate. |
| `gem5_aes_sweep.csv` | IPC of every sweep point, plus metadata miss rate and stall for the tree points. |
| `summary.json` | The statistics, κ per kernel, the κ that the over-predicted numbers imply, and the inputs. |

## Results

See `results/published_correlation/model_at_published_config.md`. The headline numbers are in
`results/README.md`, under "published_correlation".

## Limits

- κ comes from 1 core. The published systems have 4–32 cores, so more misses overlap and κ is lower there. The numbers
  the model over-predicts imply κ ≈ 0.8 for Toleo (32 cores), against our 1.19–1.33.
- Our 210 ns is an unloaded mean latency. The papers' figure is probably measured under load. The transfer mixes the
  two.
- The tree model assumes uniform access. It can't tell per-kernel locality apart at GB scale, so it gives about the
  same value for pr and bc (P10, P11).
- MorphCtr-128 counter overflow isn't modelled.
