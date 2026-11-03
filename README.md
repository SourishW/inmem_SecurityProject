# InMem — Freshness Guarantees in Disaggregated Memories

gem5 simulation infrastructure for **InMem**, a design that provides memory
freshness guarantees for CXL-attached memory by repurposing the commodity DDR5
ECC chip as a hardware root of trust, instead of using Merkle trees or
smart-memory devices.

Paper: *Freshness Guarantees in Disaggregated Memories* — Jaeyoung Park, Orhan
Unuvar, Margaret Lee (UT Austin). Final Report, May 2026, *Computer
Architecture: User System Interplay*.

Upstream: [`jaeyoung-p/inmem`](https://github.com/jaeyoung-p/inmem) ·
gem5 fork: [`jaeyoung-p/gem5_25.1.0.0`](https://github.com/jaeyoung-p/gem5_25.1.0.0)
(tracked here as the `gem5/` submodule).

---

## 1. What this models

A two-tier x86 NUMA system where the guest sees both tiers as ordinary NUMA
memory, so unmodified Linux and unmodified binaries exercise both:

| Node | Guest physical range | Meaning |
| --- | ---: | --- |
| 0 | `[0, 3 GiB)` | local DDR5, below the PCI hole |
| — | `[3 GiB, 4 GiB)` | x86 PCI/platform hole |
| 0 | `[4 GiB, 65 GiB)` | same local DDR5 node, above the hole |
| 1 | `[65 GiB, 129 GiB)` | CXL-attached memory |

Node 0 is 8 logical 64-bit DDR5-4400 channels (~218 GB/s target). Node 1 is 2
logical channels behind a single shared `CxlMemLink` (~52 GB/s target).

Two custom gem5 objects carry the contribution:

- **`CxlMemLink`** (`gem5/src/mem/cxl_mem_link.{hh,cc}`) — shared host-side
  CXL.mem bottleneck. Models shared M2S/S2M FIFOs, the `M2S Req` / `M2S RwD` /
  `S2M NDR` / `S2M DRS` message classes, real 256B flit packing with
  rollover, and a fixed per-direction base latency. Its
  `extra_data_slots` parameter is how **InMem** is modeled: metadata rides
  along in the CXL transaction as additional 16B data slots.
- **`IntegrityMemLink`** (`gem5/src/mem/integrity_mem_link.{hh,cc}`) — models
  conventional confidentiality+integrity, where each protected access issues a
  *separate hidden MAC request* below the guest cache hierarchy. This is the
  baseline InMem is compared against.

The distinction is the whole point: `IntegrityMemLink` pays for freshness
metadata with an extra memory transaction; `CxlMemLink` with extra data slots
carries it inside the existing one.

**Deliberately not modeled:** guest-visible CXL enumeration, HDM decoder
programming, CXL.io, DAX/devdax/pmem, BISnp/BIRsp, QoS telemetry, spec-level
retry buffers. Node 1 is ordinary Linux NUMA RAM from the guest's point of
view. See `HANDOFF.md` § *Current CXL Missing Pieces*.

---

## 2. Variant → paper mapping

The five variants in `step_16_gapbs_interleave_ipc` correspond to the bars in
the paper's Figure 4:

| Variant | AES latency | Integrity MAC | Extra CXL slots | L3 | Paper label |
| --- | --- | --- | --- | --- | --- |
| `baseline` | 0 ns | off | 0 | 2 MiB / 16-way | unprotected baseline |
| `aes` | 40 ns | off | 0 | 2 MiB / 16-way | **C** (confidentiality only) |
| `aes_mac` | 40 ns | **on** | 0 | 2 MiB / 16-way | **C+I** (hidden MAC requests) |
| `inmem` | 40 ns | off | **1** | 2 MiB / 16-way | **InMem** |
| `inmem_low` | 40 ns | off | **1** | 1792 KiB / 14-way | **InMem(Resize)** |

`inmem_low` models the 12.5% effective LLC capacity loss from storing one 8B
MAC per 64B line (2048 KiB → 1792 KiB).

`integrity_mac_enable` and `cxl_extra_data_slots` are mutually exclusive — the
config raises `ValueError` if both are set. They are alternative experiments,
not composable.

---

## 3. Requirements

### 3.1 Hard requirements

| Requirement | Why | Check |
| --- | --- | --- |
| **`/dev/kvm` access** | Every FS config sets `requires(kvm_required=True)` and `starting_core_type=CPUTypes.KVM`. Boot and graph generation run under KVM; only the ROI runs in detailed mode. | `python3 -c "open('/dev/kvm','r+b')"` |
| **`~/.cache/gem5/x86-ubuntu-24.04-numactl.img`** | An Ubuntu 24.04 image **with `numactl` installed**. Not in this repo, not an official gem5 resource, and no build script is included. | `ls ~/.cache/gem5/x86-ubuntu-24.04-numactl.img` |
| x86-64 Linux host | gem5 X86 KVM requires a matching host ISA. | `uname -m` |
| Network on first run | `obtain_resource("x86-ubuntu-24.04-boot-with-systemd", resource_version="5.0.0")` downloads the kernel. | — |

The original work was done on a Chameleon Cloud node (`/home/cc/inmem`, visible
throughout the docs). Both requirements have no-root workarounds — see §8.

### 3.2 Build toolchain

gem5 25.1 needs: `g++ >= 10` (C++20), `scons`, Python 3 **with dev headers and
a loadable `libpython*.so`**, and **`m4`**. `protobuf`, HDF5, libpng, and
capstone are optional — gem5 disables those features with a warning.

Without root, `scons` installs via `pip install scons` and `m4` via
`conda install -c conda-forge m4`.

---

## 4. Build

```sh
cd gem5
scons defconfig build/X86 build_opts/X86
scons build/X86/gem5.opt -j$(nproc)
```

`build_opts/X86` enables `RUBY_PROTOCOL_MESI_Two_Level` **and**
`RUBY_PROTOCOL_MESI_Three_Level` (Step 16 needs three-level). Do not switch to
`build/ALL/gem5.opt`.

### Two build gotchas

**1. Conda Python breaks the build.** If a conda Python is first on `PATH`,
scons picks up its `python3-config` but the loader cannot find
`libpython3.X.so`, and configuration dies with `Can't find a working Python
installation`. Put the system Python first:

```sh
env -u LD_LIBRARY_PATH PATH=/usr/bin:/bin:/usr/local/bin:/path/to/m4/dir \
  scons build/X86/gem5.opt -j$(nproc)
```

**2. Keep conda's `protoc` off `PATH`.** If scons finds it, gem5 links against
conda's `libprotobuf` and the resulting binary needs conda on
`LD_LIBRARY_PATH` at runtime. Protobuf is optional (trace capture only), so
exposing only `m4` from conda is cleaner — symlink `m4` into its own directory
and append just that directory.

---

## 5. Running experiments

All runs write to `step_*/artifacts/`, which is gitignored. Parsed figures go
to the top-level `artifacts/figures/`.

### 5.1 Figure 4 — GAPBS IPC overhead (the headline result)

Smoke run — checks the plumbing only, **not a measurement**:

```sh
GAPBS_SCALE=14 GAPBS_TRIALS=1 VARIANTS=baseline \
  step_16_gapbs_interleave_ipc/scripts/run_gapbs_ipc_variants.sh
```

Scale 14 is cache-resident against a 2 MiB L3, so every variant collapses to
roughly the same IPC. Use it to confirm a point runs end to end, never to
compare variants — see §8.

Full five-variant sweep (scale 16 is the practical floor):

```sh
GAPBS_SCALE=16 GAPBS_TRIALS=1 \
  step_16_gapbs_interleave_ipc/scripts/run_gapbs_ipc_variants.sh
```

Paper-scale point (scale-19 graph, bounded ROI):

```sh
GAPBS_KERNEL=pr_spmv GAPBS_SCALE=19 GAPBS_TRIALS=1 \
  ROI_WARMUP_INSTS=100000000 ROI_MAX_INSTS=100000000 \
  step_16_gapbs_interleave_ipc/scripts/run_gapbs_ipc_variants.sh
```

Kernels: `pr_spmv` (default), `pr`, `bc`, `sssp`, `cc`, `tc`. The paper reports
`bc`, `pr`, and `pr_spmv`.

Useful knobs: `VARIANTS`, `JOBS` (parallel points), `TIMEOUT_SECONDS`,
`NUM_CORES`/`OMP_THREADS`, `L3_SIZE`/`L3_ASSOC`, `ROI_CPU` (`o3` or `timing`),
`MAX_TICKS`. Results land in
`artifacts/figures/gapbs_interleave_ipc/gapbs_ipc_results.csv`.

Sizing rule from the step README: after the first point, check `simInsts` — if
below 10M raise `GAPBS_SCALE` or `GAPBS_TRIALS`; if above 100M and too slow,
lower one.

### 5.2 Figure 3 — bandwidth vs. loaded latency

One pointer-chasing latency core plus synthetic DMA read injection. Four
sweeps, one per protection model:

```sh
step_12_bw_latency_curve/scripts/run_dma_bwlat_parallel.sh              # no protection
step_13_aes_bw_latency_curve/scripts/run_aes_dma_bwlat_parallel.sh      # C
step_15_integrity_mac/scripts/run_integrity_mac_dma_bwlat_parallel.sh   # C+I
step_14_extra_cxl_data_slot/scripts/run_extra_data_slot_dma_bwlat_parallel.sh  # InMem
```

Canonical aggregate offered-rate sweep:
`8 16 32 64 128 192 224 256 GiB/s`, with
`DMA_TARGET_PER_INJECTOR=8GiB/s`, `RUBY_DIRECTORY_TBES=4096`,
`LATENCY_ITERS=65536`.

Then plot:

```sh
python3 scripts/bw_vs_latency/visualize_dma_bwlat.py <step_outdir>   # per-step
python3 scripts/bw_vs_latency/visualize_unified_dma_bwlat_csv.py     # combined
```

Step 12 timing uses TSC cycles (`rdtsc`), not `clock_gettime()`. Do not use
`clflush` in this path. The guest benchmark
(`step_12_bw_latency_curve/scripts/numa_latency.c`) is embedded into the guest
readfile and compiled inside the guest on every point.

> **Caveat carried from `HANDOFF.md`:** under Step 15, the injected DMA traffic
> also incurs MAC requests, because the Ruby directory rebuilds memory-side
> packets with its own requestor ID before they reach `IntegrityMemLink`.
> Plotted DMA bandwidth is therefore **data-only** offered/achieved bandwidth;
> account for MAC bytes separately.

### 5.3 Config-only smoke test

Validates config generation without a full simulation:

```sh
gem5/build/X86/gem5.opt \
  --outdir=/tmp/inmem_step16_smoke \
  step_16_gapbs_interleave_ipc/scripts/x86_gapbs_interleave_ipc.py \
  --variant baseline --gapbs-scale 16 --gapbs-trials 1 --max-ticks 1
```

Expected in the generated `config.ini`: exactly **one** `CxlMemLink`, with all
node-1 paths traversing it. Per-step checkers live in each `step_*/scripts/`
(e.g. `check_dma_bwlat_config.py`, `check_two_tier_config.py`).

---

## 6. Repository layout

The `step_NN_*` directories are a chronological build-up, not independent
experiments. Steps 00–11 construct and validate the two-tier NUMA platform;
steps 12–16 are the measurements.

| Directory | Purpose |
| --- | --- |
| `step_00_design_and_usage` | design summary and project constraints |
| `step_02_baseline_fs_config` | single-memory baseline FS config |
| `step_04_second_mem_ctrl` | large-memory board, second memory controller |
| `step_05_route_ranges_to_ctrls` | Ruby address-range routing validation |
| `step_06_guest_boot_with_two_ranges` | E820 multi-range guest boot |
| `step_08_expose_fast_slow_as_numa_nodes` | SRAT/SLIT NUMA exposure |
| `step_09_validate_linux_numa` | Linux NUMA boot validation |
| `step_10_kvm_to_timing_switch` | KVM → detailed-CPU ROI switch |
| `step_11_microbench_validation` | NUMA placement microbenchmarks |
| `step_12_bw_latency_curve` | **bandwidth vs. loaded latency** |
| `step_13_aes_bw_latency_curve` | **+ AES latency (C)** |
| `step_14_extra_cxl_data_slot` | **+ extra CXL data slot (InMem)** |
| `step_15_integrity_mac` | **+ hidden MAC requests (C+I)** |
| `step_16_gapbs_interleave_ipc` | **GAPBS IPC overhead (Figure 4)** |

Each step folder holds `README.md` (what and how to run), `NOTES.md`
(caveats), `scripts/`, and generated `artifacts/`.

Other top-level items:

- `AGENTS.md` — durable project rules. Read before changing CXL behavior,
  memory topology, or Step 12.
- `HANDOFF.md` — current status, validation state, open items.
- `IMPLEMENTATION_PLAN.md` — **historical only**; not the active roadmap.
- `doc/cxl_mem_model_current.md` — how the flit packer works.
- `doc/spec/cxl-spec-v3.2-markdown/` — local CXL 3.2 spec, the first reference
  for protocol decisions.
- `scripts/bw_vs_latency/` — Step 12/13/14/15 visualizers.

Paths inside the docs are written as `/home/cc/inmem/...` from the original
machine; read them as relative to this repository root.

---

## 7. No-root workarounds

Neither workaround below needs `sudo` or an administrator.

### 7.1 Building the `numactl` disk image yourself

The custom image is just the stock gem5 Ubuntu 24.04 image plus the `numactl`
binary. Everything else the guest scripts need is already present: `g++`,
`make`, `libgomp`, `libnuma.so.1`, and `gem5-bridge` / `m5` (in
`/usr/local/bin`). **Only the 36 KB `/usr/bin/numactl` executable is missing.**

On an Ubuntu 24.04 host — matching the guest, so the binary is ABI-compatible —
you can inject it with `debugfs` from `e2fsprogs`, no loop mount required:

```sh
cd ~/.cache/gem5

# 1. Fetch and unpack the stock image (md5: fb91c0ef6a6120a3411cddb7d7fce47e)
curl -LO https://dist.gem5.org/dist/develop/images/x86/ubuntu-24-04/x86-ubuntu-24.04-20250515.gz
gunzip -c x86-ubuntu-24.04-20250515.gz > x86-ubuntu-24.04-numactl.img

# 2. The image is GPT; partition 1 is a 1MB BIOS-boot stub and the ext4 root
#    is partition 2, at byte offset 4096 * 512 = 2097152.
fdisk -l x86-ubuntu-24.04-numactl.img
dd if=x86-ubuntu-24.04-numactl.img of=part2.img bs=4M \
   iflag=skip_bytes,count_bytes skip=2097152 count=4291821568 status=none

# 3. Inject the host's numactl
debugfs -w part2.img <<'EOF'
cd /usr/bin
write /usr/bin/numactl numactl
sif numactl mode 0100755
sif numactl uid 0
sif numactl gid 0
quit
EOF
e2fsck -fn part2.img          # should report no errors

# 4. Write the partition back and clean up
dd if=part2.img of=x86-ubuntu-24.04-numactl.img bs=4M \
   oflag=seek_bytes seek=2097152 conv=notrunc status=none
rm part2.img
```

Note the naming mismatch: the gem5 resource metadata and the configs say
`root_partition="1"`, but the ext4 root really is GPT partition 2. That is
gem5's own indexing convention, not an error — don't "fix" it.

### 7.2 Running without `/dev/kvm`

`step_16_gapbs_interleave_ipc/scripts/x86_gapbs_interleave_ipc.py` accepts
`--fastforward-cpu {kvm,atomic,timing}`, defaulting to `kvm` so the original
behaviour is unchanged. `requires(kvm_required=...)` follows the flag, so a
non-KVM run no longer aborts at config time.

```sh
EXTRA_ARGS="--fastforward-cpu timing" GAPBS_SCALE=14 GAPBS_TRIALS=1 \
  VARIANTS=baseline \
  step_16_gapbs_interleave_ipc/scripts/run_gapbs_ipc_variants.sh
```

This only changes how the guest boots and reaches the ROI — the measured
region still switches to the same O3 + Ruby model, so **ROI statistics remain
methodologically comparable**.

What changes is wall-clock, and the measured cost is severe. On a 24-core
Xeon-class host, `--fastforward-cpu timing` boots at roughly **206 s of
wall-clock per 26 ms of simulated time (~7900× slowdown)**. Ubuntu 24.04 with
systemd needs seconds of simulated time to reach userspace, so one KVM-less
boot extrapolates to *hours* — and it is paid on every point. A 15-point
Figure 4 sweep is not practical this way.

So treat this flag as a way to *validate the platform* without KVM, not as a
way to produce the paper's numbers. It is genuinely useful for that: a
KVM-less boot is enough to confirm the guest sees the intended NUMA map
(`node 0: [0x100000000-0x103fffffff]`, `node 1:
[0x1040000000-0x203fffffff]`), which exercises steps 04–09 end to end.

If you must generate data without KVM, boot once and take a gem5 checkpoint
after boot, then restore it per variant so the slow boot is amortised across
all points.

Note `atomic` is offered for completeness but AtomicSimpleCPU is not generally
supported alongside Ruby; prefer `timing` for KVM-less runs.

### 7.3 Simulating a 129 GiB guest on a smaller host

The topology maps 129 GiB of guest physical memory. On a host whose
RAM + swap is smaller than that, Linux's heuristic overcommit policy
(`vm.overcommit_memory=0`) refuses the mapping outright:

```
mmap: Cannot allocate memory
fatal: Could not mmap 65498251264 bytes for range [0x100000000:0x1040000000]!
```

Pass `--mmap-noreserve` to set `System.mmap_using_noreserve`, which adds
`MAP_NORESERVE`. This is gem5's supported mechanism for simulating a memory
larger than the host's and does not change simulated behaviour — only host
backing. gem5 will warn `Not reserving swap space. May cause SIGSEGV on actual
usage`, which is expected.

Budget roughly **17 GB of host RSS** regardless: that is the one-time cost of
the guest's page structs for 129 GiB plus Ruby state, not a leak. It appears
during early boot and then stays flat. On a shared machine, guard the run —
see `watchdog_gem5.sh` in the parent directory for a conservative example that
kills the simulation if it threatens host RAM or disk.

If 17 GB is too much, `--small-memory` shrinks the guest to 16 GiB (node0
3 GiB low + 5 GiB high, node1 8 GiB at `0x240000000`) via the
`SmallTwoTierMemory` subclass. **Channel counts (16/4), interleaving
granularity, DRAM timings and the shared `CxlMemLink` are inherited
unchanged**, so per-node bandwidth and latency behaviour is identical — only
capacity shrinks. Measured effect: host RSS drops from ~19 GB to ~2.5 GB, and
the guest no longer spends a long stretch of early boot initialising
`struct page` for 129 GiB.

This is a host accommodation, not a model change, and it is recorded in each
run's `step16_point.json` as `small_memory` so results cannot be silently
confused with full-capacity ones. Do not use it for capacity-sensitive
experiments.

### 7.4 Don't compile the benchmark inside the guest without KVM

`guest_gapbs_ipc.sh` builds the benchmark in the guest on every point:

```sh
c++ -O3 -std=c++11 -fopenmp -o /tmp/gapbs_kernel_roi /tmp/gapbs_kernel_roi.cc
```

That compile takes **~1 second natively**. Under a detailed CPU at ~350 KIPS
versus ~3 GIPS native it becomes **≈2.3 hours — per point**. Five variants is
11+ hours of pure compilation before any measurement. Under KVM it is free,
which is why the design does it in-guest.

Use `--prebuilt-benchmark PATH` instead. Build it statically on a matching
host, and the readfile carries it into the guest (gzip+base64); the guest
script skips the compile when the binary is already present:

```sh
c++ -O3 -std=c++11 -fopenmp -static -o /tmp/gapbs_pr_spmv_roi \
  step_16_gapbs_interleave_ipc/scripts/gapbs_pr_spmv_roi.cc
strip /tmp/gapbs_pr_spmv_roi
# then pass --prebuilt-benchmark /tmp/gapbs_pr_spmv_roi
```

Match the binary to `GAPBS_KERNEL`. Static linking avoids any guest-library
mismatch, and the benchmark enters the ROI by shelling out to `gem5-bridge`
(already in the image) rather than linked m5 ops, so a host-built binary
works unchanged. The readfile grows to ~1.2 MB, which is fine — the guest
side reads it in a loop with a 256 KB buffer.

This also reduces exposure to a second non-KVM hazard: gem5's x86 decoder
does not implement every opcode this guest uses (`sgdt_Ms`, `fwait`,
`fninit` all warn, and the netplan systemd generator dies with SIGSEGV as a
result). Under KVM those execute natively and never reach gem5's decoder.
Keeping g++ and ld out of the guest removes most of that surface.

The other configs (steps 02–15) still hardcode `CPUTypes.KVM` and
`kvm_required=True`. Apply the same three-line change if you need them.

---

## 8. Reproduction pitfalls

Three ways to get numbers that look clean and mean nothing.

**Don't run the Step 16 config script bare.** Its argparse default for L3 is
**60 MiB / 20-way**, while `run_gapbs_ipc_variants.sh` passes **2 MiB /
16-way** explicitly and the paper reports 2 MiB. A direct invocation — which
the step README's own "Config Smoke" shows — silently simulates a 30× larger
LLC. Always drive sweeps through the runner, or pass `--l3-size 2MiB
--l3-assoc 16`. Corroboration that 2 MiB is intended: the runner hardcodes
`1792KiB`/14-way for `inmem_low`, exactly the paper's 12.5 % LLC loss from
one 8 B MAC per 64 B line; against 60 MiB the equivalent would be 52.5 MiB.

**Don't shrink `GAPBS_SCALE` to save time.** Scale 14 is 16,384 vertices —
roughly a 1–2 MB working set against a 2 MiB L3, so the graph becomes
cache-resident. Every Figure 4 variant differs *only* in memory-side
behaviour (AES latency, a hidden MAC transaction, an extra CXL data slot). If
the workload never reaches memory, all five measure the same thing and every
overhead collapses toward 0 %. Scale 16 (~6 MB working set) is the project's
own default in three places and is the practical floor. The paper used 19.

**Check that the ROI actually happened.** IPC is computed from
`board.processor.switch*` stats, so a point whose `stats.txt` lacks those
entries never switched to the detailed CPU and its IPC is meaningless rather
than merely noisy. Also confirm `simInsts` is close to your `--roi-max-insts`
bound; far below means the benchmark finished before the cap. And prefer a
non-zero `--roi-warmup-insts`: without it the measured window begins with
cold caches right after the switch, inflating variants unevenly.

## 9. Validated recipe: full reproduction on a host *without* `/dev/kvm`

This is the complete procedure, verified on a 24-core / 30 GB Ubuntu 24.04
host with no root and no `/dev/kvm`. Expect **~9 h once**, then ~30–60 min
per data point. With KVM, skip all of this — boot is 1–2 minutes and the
stock flow in §5 works directly.

### Step 1 — build gem5

Per §4, including the conda-Python and `m4` gotchas.

### Step 2 — build the guest disk image

Per §7.1. Stock gem5 image plus `numactl` injected with `debugfs`.

### Step 3 — build the benchmark on the host

```sh
mkdir -p ~/prebuilt
for k in pr_spmv pr bc; do
  c++ -O3 -std=c++11 -fopenmp -static \
    -o ~/prebuilt/gapbs_${k}_roi \
    step_16_gapbs_interleave_ipc/scripts/gapbs_${k}_roi.cc
  strip ~/prebuilt/gapbs_${k}_roi
done
```

Static, so it does not depend on guest libraries. Without this each point
pays ~2.3 h compiling in-guest (§7.4).

### Step 4 — boot once and checkpoint (~9 h, do this overnight)

```sh
gem5/build/X86/gem5.opt \
  --outdir=step_16_gapbs_interleave_ipc/artifacts/m5out_bootckpt \
  step_16_gapbs_interleave_ipc/scripts/x86_gapbs_interleave_ipc.py \
  --variant baseline --gapbs-scale 16 --gapbs-trials 1 \
  --fastforward-cpu timing --small-memory --mmap-noreserve \
  --checkpoint-save ~/ckpt_afterboot
```

The checkpoint is **workload-agnostic** — it is taken when `after_boot.sh`
starts, before the benchmark runs, and each restoring run supplies its own
readfile. One checkpoint serves every variant, kernel and scale.

Progress signals, in order: `First exit: kernel booted`, then systemd units,
then `Reached target getty.target`, then `gem5 login: gem5 (automatic
login)`, then `In after_boot.sh...`, then `Checkpoint saved`.

Two things that look like hangs but are not: the `[ N.NNN]` kernel timestamp
stops advancing once systemd takes over (its `[ OK ]` lines carry no
timestamp — count units instead), and long quiet stretches during
`systemd-networkd` and snapd are normal.

Back the checkpoint up as soon as it exists. It costs 9 hours.

### Step 5 — **neutralise the Ruby cache warmup** (required)

Restoring the checkpoint as-is **deadlocks**. `RubySystem::unserialize`
replays a large cache trace and hangs on its first request; the symptom is
gem5 burning 100 % CPU while committing **zero** instructions, with no
console output. Ruby writes dirty lines back to memory during the checkpoint
drain, so memory is already coherent and the trace is only an optimisation:

```sh
cp -a ~/ckpt_afterboot ~/ckpt_nowarmup
sed -i 's/^cache_trace_size=[0-9]*$/cache_trace_size=0/' ~/ckpt_nowarmup/m5.cpt
```

Ruby then starts cold, which is harmless — `ROI_WARMUP_INSTS` re-warms the
caches under each variant's own configuration anyway.

### Step 6 — run the variants, one at a time

```sh
for v in baseline aes aes_mac inmem inmem_low; do
  OUTDIR=$PWD/step_16_gapbs_interleave_ipc/artifacts/m5out_variants \
  VARIANTS=$v GAPBS_SCALE=16 GAPBS_TRIALS=1 GAPBS_KERNEL=pr_spmv JOBS=1 \
  ROI_WARMUP_INSTS=20000000 ROI_MAX_INSTS=100000000 RUN_PARSER=0 \
  EXTRA_ARGS="--checkpoint-restore $HOME/ckpt_nowarmup --small-memory --fastforward-cpu timing --mmap-noreserve --prebuilt-benchmark $HOME/prebuilt/gapbs_pr_spmv_roi" \
    step_16_gapbs_interleave_ipc/scripts/run_gapbs_ipc_variants.sh
done
```

**`JOBS=1` is a hard requirement, not politeness.** A restore backs the full
guest eagerly and needs ~19 GB resident; two concurrent points will not fit
on a 30 GB host.

Always go through `run_gapbs_ipc_variants.sh` — it applies the correct
2 MiB/16 L3 and the `inmem_low` override. A raw `gem5.opt` invocation
inherits the config script's stale 60 MiB default (§8).

### Step 7 — parse

```sh
python3 step_16_gapbs_interleave_ipc/scripts/parse_gapbs_ipc_stats.py \
  --output-root $PWD/artifacts/figures/gapbs_interleave_ipc \
  $PWD/step_16_gapbs_interleave_ipc/artifacts/m5out_variants
```

Overhead is `(ipc_baseline / ipc_variant - 1) * 100`.

### Expected results — check your run against these

Measured on this setup (scale 16, 1 core, 16 GiB guest, L3 2 MiB/16,
`pr_spmv`, one trial). Your absolute IPC will differ with host and
configuration; the **overheads** are what should match.

| Variant | Paper § / Fig. 4 | Measured IPC | Measured overhead |
|---|---|---:|---:|
| `baseline` | unprotected | 0.277392 | — |
| `aes` = **C** | ~23 % | 0.222273 | **24.80 %** |
| `inmem` = **InMem** | ~23–25 % | 0.222284 | **24.79 %** |
| `inmem_low` = **InMem(Resize)** | ~25–28 % | 0.218266 | **27.09 %** |
| `aes_mac` = **C+I** | 25–28 % | 0.217147 | **27.74 %** |

Overhead is `(ipc_baseline / ipc_variant - 1) * 100`. All five land in the
paper's ranges, and both of its claims hold:

- **InMem ≈ C**: 24.79 % vs 24.80 %, i.e. **2.95 pp better than C+I** while
  adding a freshness guarantee C+I does not provide.
- **InMem(Resize) gives that gain back but still does not lose to C+I**:
  +2.30 pp over InMem from the 12.5 % LLC reduction, landing at 27.09 % —
  **0.65 pp better than C+I**. Matches the paper's "this gain disappears for
  InMem(Resize) … still stronger security guarantee compared to C+I without
  losing performance."

Sanity checks that your run is valid:

- Instruction counts across variants should agree to within ~0.5 %
  (ours: 25.71M / 25.82M / 25.83M). They execute one complete trial each.
- `simInsts` ≈ 25.7M at scale 16 / 1 trial, so **`ROI_MAX_INSTS` is inert** —
  the benchmark finishes before the cap. The 20M warmup still fires and
  still matters.
- `aes_mac` must show non-zero `integrityMacReadReqs` in `stats.txt`,
  otherwise the C+I hardware is configured but idle.
- Each point's `config.ini` should contain exactly **1** `CxlMemLink`;
  `IntegrityMemLink` count should be **36** for `aes_mac` and **0** otherwise.

### Important interpretation caveat

In this configuration `inmem` and `aes` come out within 0.01 pp of each
other. That is real, but it is **not** evidence that InMem's link overhead is
negligible:

```
aes    m2sPackets 248006  m2sFlits 246856  m2sSerializationTicks 952343040
inmem  m2sPackets 248006  m2sFlits 246847  m2sSerializationTicks 952343040
```

Packets ≈ flits — about **one flit per message**, so the CXL link is far from
saturated at 1 core. A 256 B flit holds 15 slots; a 64 B response needs 5,
or 6 with InMem, and both fit the same flit. The extra slot is absorbed into
existing slack and costs nothing *here*.

So Figure 4 soundly demonstrates **InMem vs C+I** (C+I's extra transactions
do reach the memory controllers and cost ~3 pp), but it does **not** exercise
InMem's own slot cost. For that, use the Step 12/14 bandwidth-vs-latency
sweep, which injects DMA load to saturate the link, or raise
`NUM_CORES`/`OMP_THREADS`. The paper's own §4.4.2 figure of 11.5–20 % link
overhead is the relevant number, and the slot arithmetic in §1 gives +16.7 %
for a 64 B line.

### Checkpoint reuse

With `cache_trace_size=0`, Ruby starts cold, so the checkpoint carries **no**
saved cache state. One consequence is useful: the same checkpoint restores
correctly into **different cache configurations** — `inmem_low` runs a
1792 KiB/14 L3 against a checkpoint captured at 2 MiB/16 with no problem. A
single 9-hour boot can therefore serve cache-size sweeps as well as variant
sweeps.

### Wall-clock budget per point (~55 min)

| Phase | Time |
|---|---|
| restore | ~1 min |
| readfile + base64/gzip decode | ~20 min |
| graph generation (scale 16) | ~10 min |
| 20M warmup | ~5 min |
| **measured ROI** | **~5 min** |

Only ~8 % is measurement. The decode dominates, so the best optimisation is
injecting the benchmark into the disk image *before* checkpointing (§7.1
technique), which removes the decode entirely.

### Diagnosing a stuck run

`kill -USR1 <gem5-pid>` triggers an intermediate stats dump (gem5 installs
`dumpStatsHandler`). It is the only way to see inside a running simulation.
Then check `stats.txt`:

- `commitStats0.numInsts` **0** with large `numCycles` and `cpi = inf` → the
  CPU is stalled, not slow. Check Ruby's `m_outstandReqHistSeqr::total` and
  the network `m_stall_time`; a single never-completing request means the
  Ruby warmup deadlock of Step 5.
- A restore prints **no** banner. To tell it from a fresh boot, look for
  `PowerState: Already in the requested power state` (restore only) or the
  absence of kernel printk.

## 10. Conventions

- **Never auto-clean run outputs.** Simulation results are expensive. Sweep
  scripts refuse to overwrite an existing point directory unless
  `OVERWRITE_POINTS=1` (per point) or `CLEAN_OUTDIR=1` (full), both of which
  prompt interactively. Prefer a fresh `OUTDIR`.
- `m5out*`, `artifacts/`, and `__pycache__` are generated output.
- `gem5/` is a separate git repository — commit to it deliberately.
- Keep smoke tests minimal; a full Step 12 sweep is not a smoke test.
- gem5 prints DDR capacity-mismatch warnings on every run. Expected: the DDR5
  interface capacity exceeds the assigned interleaved subranges.
- `TwoTierMemory` is a historical name; node 0 is now a single local node.
