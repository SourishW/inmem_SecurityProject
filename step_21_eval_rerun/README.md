# Step 21: rerun of Steps 17 and 19 on the eval_patch binary

All Section 2 baseline points (Step 17), all STREAM / MAC_old store / simulated tree points (Step 19), and the
InMem cost-model variants (Step 20, `eval_patch`) are rerun on one binary and with one method. **This step is the
way to reproduce every number in [`results/`](../results/README.md).** The run directories of the original Step 17
and Step 19 runs were deleted on 2026-12-01; their IPCs are kept in `results/step21_ipcs/old_ipcs.csv`.

- **Binary:** `gem5/build/X86_MAC/gem5.opt`, built from gem5 `be8d007` plus patches 0001, 0002 and 0003
  (`step_20_inmem_cost_model/patches/`). The tree code (0003) is inert unless a `tree_*` variant is used.
- **Method:**
  1. Restore from the per-kernel ROI checkpoint.
  2. Switch to O3.
  3. Warm up for 20M instructions.
  4. Measure for up to 100M instructions (GAPBS; the kernels end earlier: BC 11M, PR 55M, PR-SPMV 26M) or 50.3M
     instructions (STREAM, one iteration).
- **Checkpoints:** one per kernel, saved by the campaign's `ckpt` jobs from the post-boot checkpoint. In the
  original campaign `bc`, `pr_spmv` and `stream` reused Step 19's checkpoints, which had been validated against full
  runs from boot to within 0.08 %; `pr` was saved here. A fresh clone has no Step 19 checkpoints, so all four are
  saved here.
- **Configs:**
  - `step_20_inmem_cost_model/scripts/x86_inmem_eval.py` runs every variant except the trees.
  - `step_19_mac_store/scripts/x86_gapbs_macstore.py` runs `tree_b4`, `tree_b6`, `tree_b4_mac`, `tree_b6_mac` (all
    four kernels) and `tree_b4_m80` (STREAM).

## Reproduce from a fresh clone

All commands run from the repository root.

### 1. Inputs outside the repository (read-only)

These belong to ssw969 and are readable by the `lab` group on the project server. Never write to them. To use
other copies, set the environment variable in brackets when starting the campaign.

| Input | Default path | Override |
|---|---|---|
| Post-boot checkpoint | `/home/ssw969/InMem/ckpt_nowarmup` | `BOOT_CKPT` |
| GAPBS ROI binaries `gapbs_{bc,pr,pr_spmv}_roi` | `/home/ssw969/InMem/prebuilt` | `GAPBS_PREBUILT` |
| gem5 resources: kernel `x86-linux-kernel-6.8.0-52-generic-1.0.0`, disk images `x86-ubuntu-24.04-20250515.gz` and `x86-ubuntu-24.04-numactl.img` | `/home/ssw969/.cache/gem5` | `GEM5_RES_SRC` |

The campaign links the three resources into `step_17_section2_baselines/artifacts/gem5_resources/` itself. The
configs also open the numactl disk image at `~/.cache/gem5/`, so link it there once:

```sh
mkdir -p ~/.cache/gem5
ln -s /home/ssw969/.cache/gem5/x86-ubuntu-24.04-numactl.img ~/.cache/gem5/
```

The STREAM binary is built by the campaign from `step_19_mac_store/scripts/stream_roi.cc` (needs a static `g++`)
into `step_19_mac_store/prebuilt/stream_roi`.

### 2. Tools

The server has no `scons`, `m4` or `matplotlib` system-wide. The original runs used a venv and a local `m4` under
`tools/` (not tracked):

```sh
python3 -m venv tools/venv
tools/venv/bin/pip install --no-cache-dir scons==4.11.1 matplotlib==3.11.2 numpy==2.5.5
# m4 (skip if `m4 --version` works), from the GNU m4 1.4.19 tarball:
#   tar xf m4-1.4.19.tar.xz && cd m4-1.4.19 && ./configure --prefix="$OLDPWD/tools/m4" && make && make install && cd ..
```

### 3. Build gem5

```sh
git submodule update --init gem5                     # gem5 at be8d007
for p in step_20_inmem_cost_model/patches/000{1,2,3}-*.patch; do git -C gem5 apply "../$p"; done
cd gem5
PATH=$PWD/../tools/m4/bin:$PATH ../tools/venv/bin/scons defconfig build/X86_MAC build_opts/X86
PATH=$PWD/../tools/m4/bin:$PATH nice -n 10 ../tools/venv/bin/scons build/X86_MAC/gem5.opt -j4
cd ..
```

On the shared 30 GB server the original build ran at `-j4` and paused scons (SIGSTOP) whenever MemAvailable fell
below 5 GB, resuming above 8 GB. Do not build while simulations are running. The campaign refuses to start a job
while any `scons` of yours is running.

Patch 0002 is required here, although it does not change results: it cuts the RSS of a checkpoint restore from
~17 GB to ~3 GB. The campaign kills any run above `RSS_KILL_MB` (8000 MB by default).

### 4. Run the campaign

```sh
tmux new-session -d -s evalrerun "$PWD/step_21_eval_rerun/scripts/campaign.sh"
cat step_21_eval_rerun/artifacts/STATUS.md            # progress; log: step_21_eval_rerun/artifacts/logs/campaign.log
```

- `scripts/jobs.txt` lists 58 jobs: 4 `ckpt <kernel>` jobs and 54 points `<s20|s19> <kernel> <variant>`. A point
  waits for its kernel's checkpoint.
- A restarted campaign skips the jobs that have finished. Outputs go to `step_21_eval_rerun/artifacts/` (not
  tracked): `roi_checkpoints/`, `runs/<variant>_<kernel>/`, `logs/`, `attempts/` (failed tries, moved, never deleted).
- **Guards** (see the header of `campaign.sh`; every threshold can be changed through the environment):
  - It runs at most `MAX_PAR`=5 jobs at once.
  - A job starts only when MemAvailable is at least 9 GB and the repo's disk has at least 5 GB free.
  - A job is killed if MemAvailable drops below 2 GB, free disk below 2 GB, its RSS exceeds 8 GB, or memory
    pressure (PSI full) reaches 10 %.
  - Our gem5 gets `oom_score_adj=1000`, so the kernel OOM killer picks it first.
  - A failed job is retried up to 3 times.
- **Original result:** all jobs finished with no failures, about 3.1 GB RSS per run. The 42 first jobs took about
  2.5 h of wall time; the tree jobs were added on 2026-12-02 (13 more jobs, no failures, 3.0–3.1 GB RSS each).
  Saving a checkpoint fast-forwards from boot to the ROI: about 42 min for BC (Step 17) and 12 min for STREAM
  (Step 19).
- **Not yet tested:** a full campaign from a fresh clone, where all four checkpoints are saved here. Gem5 is
  deterministic, and the `pr` checkpoint was saved this way, so the IPCs should match; check
  `artifacts/figures/inmem_cost_model/rerun_vs_old.txt` after the run.

### 5. Figures and tables

```sh
tools/venv/bin/python -I step_21_eval_rerun/scripts/make_figures.py
cp artifacts/figures/section2_baselines/*  results/section2_baselines/   # then drop repro_check.txt
cp artifacts/figures/mac_store/*           results/mac_store/
cp artifacts/figures/inmem_cost_model/*    results/inmem_cost_model/
cp step_21_eval_rerun/artifacts/parsed/gapbs_ipc_results.csv results/step21_ipcs/
```

`make_figures.py` parses every point with the Step 16 parser, then runs the Step 17 and Step 19 figure scripts on
this step's data and draws the old-vs-new model figure. It writes to `artifacts/figures/` (not tracked); copy the
results into `results/` as above. Tested from a clean export of the repository on the existing run data: every
CSV, MD and JSON in `results/` was reproduced exactly (PDFs differ only in their creation date).

### 6. Comparison with published numbers

```sh
tools/venv/bin/python -I step_21_eval_rerun/scripts/compare_published.py   # writes results/validation/ directly
```

Reads only tracked files: `scripts/published_numbers.csv` (published numbers entered by hand, each with its paper
section or figure, the exact quote and any conversion) and the tables in `results/`. Run it after step 5 has updated
`results/`. The papers are not in the repository; the citations are listed in `results/README.md`.

## Outputs

| Directory (`results/`, generated in `artifacts/figures/`) | Content |
|---|---|
| `section2_baselines/` | Fig 4 (GAPBS), with two cost-model bars: InMem(Resize) and the 256 KiB store. Also the tree, Toleo and ShieldCXL estimates, C2, and the Fig 3 model. Rerun data only. |
| `mac_store/` | STREAM figure: old-model and cost-model (green) InMem bars, simulated trees, and analytic estimates |
| `inmem_cost_model/inmem_old_vs_new_model.*` | **Old InMem model vs eval_patch cost model.** (a) MAC_old in the LLC; (b) dedicated store; (c) what the new model charges, measured in the same runs |
| `inmem_cost_model/rerun_vs_old.txt` | IPC of the rerun vs the deleted Step 17 and Step 19 runs |
| `step21_ipcs/` | Parsed stats of every point, and the IPCs of the deleted runs |
| `validation/` | Our baseline overheads vs numbers published for the same schemes (`compare_published.py`, step 6) |

## Results

### Overhead vs unprotected

| Configuration | BC | PR | PR-SPMV | STREAM | GeoMean |
|---|---|---|---|---|---|
| MAC_old in LLC, old model | 33.4 % | 27.6 % | 27.1 % | 26.9 % | 28.7 % |
| MAC_old in LLC, cost model | 36.5 % | 30.8 % | 31.4 % | 27.1 % | 31.4 % |
| Dedicated store, old model (unlimited, free) | 22.6 % | 22.8 % | 24.8 % | 27.9 % | 24.5 % |
| Dedicated store, cost model (256 KiB) | 25.6 % | 25.8 % | 29.1 % | 29.5 % | 27.5 % |
| SGX-style tree (B4), no MAC check | 39.9 % | 27.0 % | 29.5 % | 31.0 % | 31.8 % |
| SGX-style tree (B4) + 10 ns check, all reads | 45.7 % | 32.6 % | 35.8 % | 38.5 % | 38.0 % |
| Morphable-shaped tree (B6), no MAC check | 22.7 % | 22.9 % | 24.9 % | 28.2 % | 24.6 % |
| Morphable-shaped tree (B6) + 10 ns check, all reads | 28.7 % | 28.4 % | 31.9 % | 33.8 % | 30.7 % |

All tree rows are simulated. The trees protect local + CXL memory, have 128 KiB of metadata cache in total, pay no pads, and B6 has no
counter overflow; InMem checks CXL reads only and has a 256 KiB store or uses the LLC. At InMem's scope the trees are *estimated* at
30.8 % (B4) and 27.4 % (B6) GeoMean; see `results/section2_baselines/like_for_like_trees.md`.

### Why the cost model differs

The new model charges the following costs. They are measured in the cost-model runs.

- **Reads:** each CXL read pays 50 ns instead of 40 ns, because the MAC is verified on the host before the data is
  used.
- **Compare-and-swap:** 100 % of CXL writes are compare-and-swaps in the ECC chip.
  - The 20 ns same-bank-group spacing did not limit bandwidth in the Step 20 unit test (sequential writes spread over 8
    bank groups). It was not isolated here: no `inmem_cost_nocas` runs were made.
- **Engines and pads:** queueing at the AES and MAC engines is negligible, and no pad stalls at 1× pad throughput.
- **MAC_old misses:** with a 256 KiB store, STREAM misses MAC_old on 11 % of writes. That is 1.1 extra line reads
  per 1k instructions, each waiting about 190 ns.
- **STREAM, MAC_old in LLC:** the cost model adds only +0.2 pp. The cause was not isolated. Both models run
  faster here than with the full L3 (`inmem`); why a smaller L3 helps STREAM is unexplained.

### Rerun vs the old runs

- **Step 19 points:** identical, for every variant the patch does not change.
- **Step 17 points:** within 0.13 %, except `bc aes_mac` (−0.52 %). The Step 17 points were full runs from boot;
  the reruns restore from ROI checkpoints.

## Files changed outside this step

- `step_20_inmem_cost_model/scripts/x86_inmem_eval.py` gains the variants `inmem_cost_mac128k` and
  `inmem_cost_mac1m`.
- `step_20_inmem_cost_model/patches/0003-integrity-tree-mem-link.patch`: the counter-tree code (`IntegrityTreeMemLink`).
- `step_17_section2_baselines/scripts/{make_figures,tree_model}.py` and `step_19_mac_store/scripts/make_figures.py`:
  - Input and output paths can now be set through environment variables (`S17_*`, `S19_*`). The defaults are
    unchanged.
  - The cost-model bars were added.
- All scripts of Steps 17, 19 and 21 find the repository from their own location (no absolute paths).

## Caveats

- `inmem_mac0` and `inmem_mac256k` on `bc` and `pr_spmv` (Step 19, old model) were deleted but not rerun. Only their
  IPCs remain, in `results/step21_ipcs/old_ipcs.csv`.
- The dedicated-store rows mix two changes: unlimited to 256 KiB, and free to charged. The like-for-like STREAM pair is
  `inmem_mac256k` 28.4 % vs `inmem_cost_mac256k` 29.5 % (+1.1 pp).
- The figure shows what the new model charges. It does not validate the model against hardware.
