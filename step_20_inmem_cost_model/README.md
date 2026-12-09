# Step 20 — InMem cost model (intermediate report, Next Steps, "Limitation 1")

## What the report asks for

> InMem's gem5 model represents the cost of the design only as a larger CXL
> message. It does not model the compare-and-swap latency in the ECC chip, the
> extra read required when the processor writes a line whose MAC is not cached,
> or any cryptographic operation.

Before this step, `inmem` was two things:
- one extra 16 B slot on every CXL data message;
- a fixed 40 ns added in **every** memory controller, to every response. On
  node1 that is the controller inside the CXL device, so the 40 ns sat on the
  device side, with unlimited throughput.

| Missing cost (report) | Where it is now modeled | Knob(s) |
|---|---|---|
| Compare-and-swap in the ECC chip | node1 DRAM timing (`DRAMInterface`) | `ecc_cas_on_write`, `tCCD_L_WR_CAS`, `tECC_CAS` |
| ECC-chip pad AES (one-time pad per transaction) | node1 DRAM timing, per rank | `ecc_pad_interval`, `ecc_pad_depth`, `ecc_pad_blocks_per_{read,write}` |
| Extra read on a write whose MAC is not cached | `MacStoreLink` MAC_old store (Step 19) | `enable`, `entries`, `fetch_bytes` |
| Host crypto: data AES, MAC verify / MAC_new, link pads | `MacStoreLink`, host side of each CXL channel | `crypto_enable`, `aes_*`, `mac_*`, `pad_blocks_per_*` |

All knobs default off. With the defaults the timing of every existing variant
is unchanged: `config.ini` gains the new `DRAMInterface` parameters at their
off values, and `stats.txt` gains the new (zero) stats.

## Quick start (group members)

The gem5 changes are a patch against the submodule commit (`be8d007`), not a
gem5 branch. From a checkout of the `eval_patch` branch:

```sh
git submodule update --init gem5                     # gem5 at be8d007
git -C gem5 apply ../step_20_inmem_cost_model/patches/0001-inmem-cost-model.patch
# optional, no effect on results; checkpoint restore ~17 GB -> ~3 GB RSS:
git -C gem5 apply ../step_20_inmem_cost_model/patches/0002-optional-zero-page-checkpoint-restore.patch
# optional, only for the simulated-tree variants (tree_*, Steps 19/21); apply after 0001 and 0002:
git -C gem5 apply ../step_20_inmem_cost_model/patches/0003-integrity-tree-mem-link.patch
cd gem5 && scons build/X86/gem5.opt -j4 && cd ..     # MESI_Three_Level X86 build, as before

S=step_20_inmem_cost_model/scripts
$S/run_unit.sh                                       # ~2 min, < 1 GB: expect 14/14 PASS
$S/run_eval.sh variants
$S/run_eval.sh roi-ckpt stream                       # once per kernel (restores the boot checkpoint)
$S/run_eval.sh run stream inmem                      # one point from the ROI checkpoint
$S/run_eval.sh run stream inmem_cost
```

- `run_eval.sh` runs **one** point per call and refuses to start without
  headroom (default 21 GB MemAvailable; set `MEM_START_MB=5000` with patch
  0002). It kills the point when MemAvailable or disk falls below 2 GB, moves
  incomplete outputs aside (never deletes), and writes to
  `artifacts/eval/runs/<variant>_<kernel>/`. Run points one at a time on the
  shared 30 GB server, and don't build gem5 while a point is running.
- Defaults match Steps 16–19: 1 core, O3 ROI, 20M warmup + 100M measured
  instructions, GAPBS scale 16, boot checkpoint
  `/home/ssw969/InMem/ckpt_nowarmup` (`BOOT_CKPT` to override). Benchmark
  binaries are built statically into `prebuilt/` on first use. The boot
  checkpoint and the gem5 resources are ssw969's, read-only and readable by
  the `lab` group; setup in the Step 21 README.
- To reproduce the results in `results/` (Steps 17–21), use the Step 21
  campaign: [`step_21_eval_rerun/README.md`](../step_21_eval_rerun/README.md).
- Write-heavy first: `stream`, then the GAPBS kernels (read-dominated). The
  comparison the report needs is `inmem` vs `inmem_cost` (and `baseline`,
  `aes`, `aes_mac` for context); the other `inmem_cost_*` variants each turn
  one cost off or sweep it.
- Useful stats: `simInsts`/`numCycles` (IPC);
  `board.memory.node1_mac_store_links*.{cryptoReads,readCryptoTicks,writeCryptoTicks,aesQueueTicks,macFetches,fetchStallTicks}`;
  `board.memory.slow_ctrls*.dram.{eccCasWrites,eccPadStallTicks}`.

## The model

### ECC chip (device side, `gem5/src/mem/dram_interface.{hh,cc}`, `DRAMInterface.py`)
- **Compare-and-swap.** To compare `MAC_old` the ECC chip must first read the
  stored MAC, so every write is a read-modify-write. In DDR5 the cost of an
  internal RMW is the longer same-bank-group write-to-write spacing. With
  `ecc_cas_on_write`, writes use `tCCD_L_WR_CAS` in place of `tCCD_L_WR`.
  `tECC_CAS` optionally delays when the write commits (write recovery, the
  bank's precharge). The variants leave it at 0.
- **Pad AES.** Each burst consumes `ecc_pad_blocks_per_{read,write}` pad blocks
  from one AES engine per rank. `C_t` is known ahead, so pads are precomputed
  into a buffer of `ecc_pad_depth`. A burst waits only when the buffer is empty
  (token bucket, one block per `ecc_pad_interval`). With the Step 18 pad fix
  a write still needs one block (`MAC_old ‖ MAC_new` = one 16 B block).
- Stats under `mem_ctrl.dram`: `eccCasWrites`, `eccPadBlocks`,
  `eccPadStallTicks`.

### Host side (`gem5/src/mem/mac_store_link.{hh,cc}`, `MacStoreLink.py`)
One `MacStoreLink` per node1 channel, between the Ruby directory and the CXL
link. With `inmem_host_crypto` the node1 memory controllers get
`aes_latency = 0` and the AES moves here.
- **Read response:** decrypt (`aes_latency`, after the engine frees up), then
  check the MAC over the plaintext (`mac_latency`). The response waits for
  the check if `mac_verify_blocking`. With `aes_counter_mode` the keystream
  is generated while the read is in flight, so only engine contention shows.
- **Write:** encrypt and compute `MAC_new` in parallel. The write waits in the
  link until both are done. It waits per line, so requests to other lines are
  not blocked behind it, and later requests to the same line keep their order.
- **Engines:** one pipelined AES engine (one 16 B block per
  `aes_block_interval`) and one MAC engine (one line per `mac_interval`) per
  channel. A 64 B line is 4 AES blocks, plus the link pad blocks.
- **MAC_old store:** unchanged from Step 19. A miss now reads `fetch_bytes`;
  the cost variants use 64, i.e. the whole line, as in Algorithm 1.
- Stats under `node1_mac_store_links*`: `cryptoReads`, `cryptoWrites`,
  `readCryptoTicks`, `writeCryptoTicks`, `aesBlocks`, `aesQueueTicks`,
  `macOps`, `macQueueTicks`, plus the Step 19 store stats.

### Wiring (`gem5/src/python/gem5/components/memory/tiered.py`)
New `TwoTierMemory` arguments: `inmem_host_crypto`, `inmem_aes_counter_mode`,
`inmem_aes_block_interval`, `inmem_mac_latency`, `inmem_mac_interval`,
`inmem_mac_verify_blocking`, `inmem_pad_blocks_per_write`, `inmem_ecc_cas`,
`inmem_tccd_l_wr_cas`, `inmem_ecc_cas_latency`, `inmem_ecc_pad_interval`,
`inmem_ecc_pad_depth`, `mac_store_fetch_bytes`. They apply to node1 only.
`inmem_host_crypto` and `mac_store_enable` cannot be combined with
`integrity_mac_enable` (C+I).

## Variants (`scripts/x86_inmem_eval.py`)

| Variant | Differs from `inmem_cost` |
|---|---|
| `inmem_cost` | — : `inmem_low` (MAC_old in the LLC, L3 −12.5 %) + host AES 40 ns, MAC 10 ns blocking, CAS (`tCCD_L_WR` 20 ns), ECC pad AES at 1× burst rate |
| `inmem_cost_nocas` | no compare-and-swap |
| `inmem_cost_v0` | MAC check off the critical path |
| `inmem_cost_ctr` | counter-mode AES |
| `inmem_cost_pad05` / `_pad025` | ECC-chip pad AES at 0.5× / 0.25× the burst rate |
| `inmem_cost_mac0` / `_mac256k` | separate MAC_old store of 0 / 256 KiB, full L3, whole-line read on a miss |

Also available: `baseline`, `aes`, `aes_mac`, `inmem`, `inmem_low`,
`tdx_ci_v10`, and Step 19's `inmem_mac{0,32k,128k,256k,1m}` (finite store,
old device-side AES). Not run yet on workloads.

## Unit test (`scripts/unit_inmem_cost.py`, `scripts/run_unit.sh`, `scripts/check_unit.py`)

A traffic generator (or MemTest) → `MacStoreLink` → one DDR5 controller. No
caches, CXL link or workload. Each case runs in seconds and uses < 1 GB.

```sh
step_20_inmem_cost_model/scripts/run_unit.sh      # writes artifacts/unit_<timestamp>/
GEM5=/path/to/gem5.opt step_20_inmem_cost_model/scripts/run_unit.sh   # another binary
```

Result (2026-12-01, `artifacts/unit_<timestamp>/`): **14/14 PASS**.

| Check | Result |
|---|---|
| AES moved to the host, not doubled | read latency 105.2 ns device-side vs 105.2 ns host-side |
| Blocking MAC verify | +10.0 ns |
| Counter-mode AES | 40.0 ns saved (keystream hidden behind the access) |
| Compare-and-swap on every write | 49805 CAS / 49805 write bursts |
| CAS spacing applied (200 ns probe) | write bandwidth 15.99 → 2.25 GB/s |
| CAS at 20 ns, sequential writes | 15.99 → 15.96 GB/s: **hidden**, see below |
| ECC-chip pad AES at 0.25× | read bandwidth 16.14 → 4.10 GB/s (cap 4.41) |
| MAC store of 0 entries | every write fetches (19771 / 19771) |
| MemTest, 4 testers sharing every line, all features on | 5000 loads each, data correct; 2787 fetches, 3073 requests held |

**Finding: at 20 ns the compare-and-swap is free for a sequential write
stream.** The controller spreads it over all 8 bank groups, so each group sees
a write only every ~29 ns (8 × 3.632 ns), longer than the 20 ns RMW spacing.
The cost appears only when writes crowd into a bank group (many writes, few
banks), or with a longer spacing. Whether that happens on real workloads is
what the `inmem_cost` vs `inmem_cost_nocas` runs will show.

**Bug found and fixed by the MemTest case.** The hidden fetch is a `NO_ACCESS`
read at the line's own address; its response carries an unwritten buffer.
While that response waits in the memory controller's response queue, gem5's
functional lookup matched it and returned garbage (MemTest: "returns ff,
expected f9"). Timing was unaffected; functional reads were not. The fetch is
now marked `Request::SECURE`, which functional (non-secure) accesses never
match. Nothing on the node1 path uses the secure bit. The C+I baseline's
`IntegrityMemLink` builds its MAC packets the same way and likely has the
same functional-read issue (not changed here).

## Full-system smoke test (2026-12-01)

`run_eval.sh run stream inmem_cost` from a STREAM ROI checkpoint, with 1M warmup
and 2M measured instructions (X86 build with patches 0001 + 0002). It finished
in 92 s with exit 0. **This is a wiring check, not a measurement.**
- `config.ini`: 4 `MacStoreLink`s with crypto on and the store off; node1
  controllers `aes_latency=0`; node1 DRAM `ecc_cas_on_write=true`,
  `tCCD_L_WR_CAS=20ns`, pad interval 3.632 ns; L3 1792 KiB.
- `stats.txt`:
  - 47,147 reads, each delayed by 50 ns on average (AES 40 + MAC 10).
  - 17,524 writes, each delayed by 40 ns on average.
  - 17,421 of 17,421 node1 write bursts were compare-and-swap.
  - No ECC-pad stalls at 1×.
  - No MAC fetches, as expected with MAC_old in the LLC.

## Assumptions and limits
- **Value to verify:** `tCCD_L_WR_CAS = 20 ns` is the DDR5 same-bank-group
  write-to-write spacing when the second write is a read-modify-write
  (max(32 nCK, 20 ns) in JESD79-5). Check it against JESD79-5C before quoting
  it. gem5's `DDR5_4400_4x8` uses 5 ns for ordinary writes.
- The MAC latency (10 ns), AES engine rate (one block per 0.5 ns) and ECC-chip
  AES rate are assumptions, swept by the variants above, not measurements.
- **Write acknowledgement.** gem5's memory controller acknowledges a write
  when it enters the write queue. Algorithm 2 acknowledges after the
  compare-and-swap. The model keeps the early ack (a failed CAS would be
  reported asynchronously). The CAS cost shows up as write-drain bandwidth,
  not as ack latency.
- Node0 (local DDR) keeps the old fixed AES in its controllers and has no
  InMem costs: InMem protects only the CXL node (modeling limitation L3).
- gem5 x86 has no true no-fill writes (Step 19 README), so on GAPBS/STREAM
  MAC_old misses come only from store capacity.
- No functional crypto: the model is timing only (the pad fix is checked
  functionally in Step 18).

## Files

| Path | What |
|---|---|
| `patches/0001-inmem-cost-model.patch` | gem5 changes: ECC-chip model in `DRAMInterface`, `MacStoreLink` (MAC_old store + host crypto), `TwoTierMemory` knobs |
| `patches/0002-optional-zero-page-checkpoint-restore.patch` | optional `physical.cc` restore speed-up; no effect on results |
| `patches/0003-integrity-tree-mem-link.patch` | simulated counter tree (`IntegrityTreeMemLink`, Steps 19/21); apply after 0001 + 0002 |
| `scripts/x86_inmem_eval.py` | full-system config, all variants |
| `scripts/run_eval.sh` | guarded runner: ROI checkpoint, one point |
| `scripts/stream_roi.cc` | STREAM with ROI hypercalls |
| `scripts/unit_inmem_cost.py`, `run_unit.sh`, `check_unit.py` | unit test |
