# Step 19 — finite MAC_old store (modeling limitation L2: not every MAC fits on the host)

**Status:** done and superseded. Every point of this step was rerun in Step 21 on one binary and one method, and the
original run directories were deleted; their IPCs are in `results/step21_ipcs/old_ipcs.csv`. **To reproduce the
results, follow [`step_21_eval_rerun/README.md`](../step_21_eval_rerun/README.md)**, which uses this step's config
(`scripts/x86_gapbs_macstore.py`, for the tree variants), STREAM source and figure script. Results:
[`results/mac_store/`](../results/README.md). This README documents the model and how the first runs were made.
The gem5 code described here is in `step_20_inmem_cost_model/patches/`: `MacStoreLink` in 0001, the zero-page
restore in 0002, `IntegrityTreeMemLink` in 0003.

## What it models

InMem sends `MAC_old` with every write. Two variants model where it lives:

- **`inmem`** assumes it is always on chip.
- **`inmem_low`** also takes 12.5 % of L3 to pay for keeping it there.

Neither models the case where `MAC_old` is **not** on the host: a dedicated MAC
cache that misses, writes to lines that were never read (streaming or
non-temporal stores, page zeroing), or non-inclusive hierarchies.

`MacStoreLink` (new gem5 SimObject, `gem5/src/mem/mac_store_link.{hh,cc}`,
`MacStoreLink.py`) sits host-side in front of each of the 4 CXL channels
(Ruby → MacStoreLink → CxlMemLink):

- **Read response:** insert the line's MAC (it arrives with the data).
  Set-associative, LRU, hashed index (channels interleave at 64 B).
- **Write, MAC hit:** forward as usual.
- **Write, MAC miss:** issue a hidden MAC-only read (`Request::NO_ACCESS`,
  8 B, at the line's own address, because the MAC is in that line's ECC chip)
  through the CXL link and DRAM. **Hold the write** until it returns, then
  forward it and insert the MAC.
- **Any request to a line with a fetch in flight:** held behind it, so
  per-line order and functional correctness are kept. Functional accesses
  check held packets.
- **Disabled (default):** not instantiated. Every existing variant and config
  is unchanged.

Stats under `board.memory.node1_mac_store_links*`: `readFills`, `writeHits`,
`writeMisses`, `macFetches`, `fetchStallTicks`, `heldBehindFetch`, `evictions`,
`rejectedReqs`.

## Variants (`scripts/x86_gapbs_macstore.py`, a copy of Step 17's ROI-checkpoint config)

| Variant | Store (total over 4 channels) | Note |
|---|---|---|
| `inmem_mac0` | 0 | every write fetches `MAC_old`: worst case |
| `inmem_mac32k` / `128k` | 32 / 128 KiB | small dedicated MAC caches |
| `inmem_mac256k` | 256 KiB | same SRAM as InMem(Resize) takes from the 2 MiB L3, but with full L3 |
| `inmem_mac1m` | 1 MiB | |

All variants use AES 40 ns, +1 CXL slot, and full 2 MiB L3, like `inmem`.

## Build (separate binary `build/X86_MAC`, so `build/X86` stayed free for the Step 17 queue)

Build `gem5/build/X86_MAC/gem5.opt` from gem5 `be8d007` plus patches 0001–0003, with the commands in the Step 21
README (§3). The original build ran at `-j4` under a memory/disk guard (scripts kept in the untracked `tools/`):

| Condition | Action |
|---|---|
| MemAvailable < 5 GB, or `/home` free < 7 GB | **pause** scons (SIGSTOP) |
| MemAvailable > 8 GB and `/home` free > 9 GB | resume |
| `/home` free < 4 GB | **kill** the build |

The guard wrote the build's exit status to `tools/build_gem5_mac.status`. The drivers below refuse to start unless
that file contains `0`; after a successful build by hand, create it with
`mkdir -p tools && echo 0 > tools/build_gem5_mac.status`.

## How the first runs were made

**Use `scripts/roi_driver.sh` (ROI checkpoints).** The fast-forward from boot
to the start of the measured window is the same for every variant. So it is
paid once per kernel: a checkpoint at "ROI begins" is saved and restored for
every variant.
- GAPBS kernels reuse Step 17's checkpoints when they exist (read-only).
- STREAM gets its own (~12 min).
- Each kernel whose checkpoint is saved here is validated once: `<k> baseline`
  through the full flow vs from the checkpoint. The IPC difference goes to
  `artifacts/roi_ckpt_validation.txt`. Over 1 % it is flagged UNVALIDATED.
- The ROI cap is `ROI_MAX_INSTS` (default 100M, like Step 16). Set e.g.
  `ROI_MAX_INSTS=40000000` in the tmux command for faster STREAM points.

`scripts/driver.sh` (full flow per point) is kept as a fallback.

From the repository root (the scripts find the repo from their own location):

```sh
tmux new-session -d -s step19 "$PWD/step_19_mac_store/scripts/roi_driver.sh"
cat step_19_mac_store/artifacts/STATUS.md
```

Inputs outside the repo are the same read-only ssw969 files as in Step 21 (post-boot checkpoint, GAPBS ROI
binaries, gem5 resources); these drivers use the default paths only (no overrides).

`scripts/driver.sh` is the Step 17 driver with the same guards:
- Start a point only with ≥ 21 GB MemAvailable and ≥ 5 GB `/home` free.
- Kill a point at < 2 GB of either, move it aside (never delete it), and retry.
- 110 min hang timeout.

It adds:
- It refuses to start unless the X86_MAC build status is 0.
- It blocks on **Step 17's** `driver.lock`, so it never runs next to the
  Step 17 queue or `roickpt`.
- It waits while any other `gem5.opt` of this user is running.

The queue (`scripts/queue.txt`) holds BC and PR-SPMV × {`inmem_mac0`,
`inmem_mac256k`}: about 55 min each, ~18 GB peak RSS, ~21 MB each.

## STREAM (`scripts/stream_roi.cc`, binary `prebuilt/stream_roi`)

The binary is not tracked. The Step 21 campaign builds it if missing; by hand:

```sh
mkdir -p step_19_mac_store/prebuilt
g++ -O2 -static -fno-tree-loop-distribute-patterns -fno-builtin \
    -o step_19_mac_store/prebuilt/stream_roi step_19_mac_store/scripts/stream_roi.cc
strip step_19_mac_store/prebuilt/stream_roi
```

Single-threaded STREAM copy / scale / add / triad with the same harness as
GAPBS: the same arguments, `gem5-bridge hypercall 4/3` around the timed loop,
and arrays initialized before the ROI.
- `-g 16` gives 3 × 16 MiB arrays (24× the L3).
- Each iteration is ~32M instructions, so the 20M warmup + 100M ROI cap
  covers about 3 iterations.
- Built static, plain SSE2, with `-fno-tree-loop-distribute-patterns
  -fno-builtin`, so the loops stay loops and are not turned into
  `memcpy` calls.
- Checked natively: the checksum matches the closed form.
- The driver takes `prebuilt/<kernel>_roi` from this step before
  ssw969's GAPBS binaries.

Queue (`scripts/queue.txt`): STREAM × {baseline, inmem, inmem_mac0,
inmem_mac256k, aes, inmem_mac128k, inmem_mac1m}, then the GAPBS sanity points.
Estimated ~45–55 min per STREAM point: smaller readfile decode, 120M O3
instructions.

### gem5 does not model non-temporal stores

Every `MOVNT*` is modeled as an ordinary cached store (`warn_once "...
Ignoring non-temporal hint, modeling as cacheable!"` in
`gem5/src/arch/x86/isa/insts/**/move_non_temporal.py` and `move.py`
`MOVNTI`). Ruby MESI_Three_Level also always fetches the line from memory on a
store miss. So **every written line is read first**, and its MAC arrives with
that read.

Consequences for these runs:
- MAC misses come **only from store capacity** (a line's MAC is evicted between
  its fill and its writeback). They never come from no-fill writes.
- Real streaming stores would skip the read and pay a MAC-only fetch instead.
  Relative to gem5, real hardware has less read traffic and more
  `MAC_old` fetches.
- Modeling true no-fill writes needs a Ruby change (full-line write
  without a fetch) plus `MacStoreLink` seeing those writes as misses. Not done.

## Config-only check (2026-12-01 12:11, output in the untracked `artifacts/config_check/inmem_mac256k/`)

The X86_MAC binary started `inmem_mac256k` (STREAM) and built the full system. It passed gem5's
init checks (all ports connected) and simulated the fresh boot for ~10 min before being killed.
**This was not a measurement.**

`config.ini` results:
- 4 `MacStoreLink`s, each between Ruby `directory_controllers32..35.memory_out_port` and
  `slow_cxl_link.cpu_side_ports[i]`.
- `entries=8192`, `assoc=16`, `mac_bytes=fetch_bytes=8`, `extra_data_slots=1`.
- Diffed against Step 17's `inmem_bc_g16_n1/config.ini`, the **only** differences are the
  4 new objects, the 4 rewired directory/CXL ports, and the readfile path. The rest of the system is
  identical.

Not yet tested: timing behaviour (MAC fetches, held writes). The first real point covers that.

## Counter tree, simulated (`IntegrityTreeMemLink`, variants `tree_b4` / `tree_b6`)

These variants replace the analytical tree estimates with a simulated SGX-MEE-style counter tree.

- **Variants:** `tree_b4` is SGX MEE (8 counters per line, arity 8). `tree_b6` has the Morphable-counter shape
  (128/128), without counter morphing. Both use AES 40 ns at the controller and add no CXL data slot.
- **Placement:** one tree per memory node. The node0 tree sits on the 32 Ruby directory to DDR5 controller ports.
  The node1 tree sits on the 4 directory to `slow_cxl_link` ports, so CXL metadata crosses the CXL link.
- **Metadata cache:** 64 KiB per tree, 8-way, LRU, write-back.
- **Hidden metadata region:** at the top of each node, routed to the owning channel. For node0 that is 9 levels in
  `[0x1edb6db40, 0x240000000)`; for node1, 8 levels.
- **Reads** go to memory at once. The response is released only when the data has returned and the counter line plus
  every uncached ancestor has arrived. Missing levels are fetched in parallel (optimistic, as in the analytical model).
- **Writes** are held until their counter chain is present, then they dirty the counter line.
- **Dirty evictions** write back and dirty the parent, fetching it if needed.
- **Ordering:** requests to the same line keep their order, and functional accesses see held writes.
- **Not modeled:** MAC traffic (MACs assumed in ECC bits), counter overflow re-encryption, and one global cache
  (it is per node here).
- **Stats** (`board.memory.node{0,1}_tree.*`): `reads`, `writes`, `ctrHits`, `ctrMisses`, `fetchesPerLevel`,
  `metaWritebacks`, `readVerifyStallTicks`, `writeHoldTicks`.
- **Python wiring:** `tiered.py` `_configure_trees()`. It raises ValueError if combined with the C+I MAC link or the
  MAC store.
- **Launch:** `scripts/run_extra.sh "stream tree_b4" "stream tree_b6"`, with the same gating and guards as the
  scheduler.

## Caveats

- **GAPBS is read-dominated**, so expect small effects. The point of these runs
  is a functional/timing sanity check of the model. The real test is
  write-heavy / streaming work (STREAM with `movnt`, SPEC `lbm`/`bwaves`;
  planned, not done).
- The hidden fetch is charged like a data read: one DRAM burst, the AES
  latency at the controller (a fixed latency there, as for every data read), and one CXL request plus a
  2-slot response.
- **Not yet modeled:** the `spill` mode (misses served from node0); `MAC_new`
  compute occupancy; and the drain/checkpoint of in-flight held writes. Don't
  *save* checkpoints with this enabled; restoring is fine.
- The store is per channel (total / 4), not one shared structure.
