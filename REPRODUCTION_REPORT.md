# Reproducing *Freshness Guarantees in Disaggregated Memories* (InMem)

**A reproduction report for Figure 4, on commodity hardware without
virtualization support.**

Target paper: Jaeyoung Park, Orhan Unuvar, Margaret Lee, *Freshness
Guarantees in Disaggregated Memories*, Final Report, May 2026, UT Austin
(Computer Architecture: User System Interplay).

Artifact under test: `jaeyoung-p/inmem` @ gem5 `be8d007`
(fork of gem5 v25.1.0.0, 9 commits, +3581/−43 across 26 files).

---

## Abstract

We reproduce Figure 4 of the InMem paper — the GAPBS IPC overhead of five
protection configurations — on a shared 24-core / 30 GB Ubuntu 24.04 host
with **no root access and no `/dev/kvm`**. All five bars fall within the
paper's stated ranges, and both of the paper's quantitative claims hold.

Reaching that result required solving six environment blockers the artifact
does not document, the most consequential being a **deadlock in gem5's Ruby
checkpoint restore** that presents as a healthy-looking simulation executing
zero instructions.

We also report one interpretive finding the original figure does not make
explicit: in the 1-core configuration of Figure 4, the CXL link is
unsaturated, so InMem's extra data slot is absorbed into existing flit slack
and costs essentially nothing. Figure 4 therefore demonstrates InMem's
advantage *over C+I* soundly, but does not exercise InMem's own link
overhead.

---

## 1. What the artifact models

The simulator builds a two-tier x86 NUMA system in which the guest sees both
tiers as ordinary NUMA memory, so unmodified Linux and unmodified binaries
exercise both:

| Node | Guest physical range | Meaning |
| --- | ---: | --- |
| 0 | `[0, 3 GiB)` | local DDR5, below the PCI hole |
| — | `[3 GiB, 4 GiB)` | x86 PCI/platform hole |
| 0 | `[4 GiB, 65 GiB)` | same local DDR5 node, above the hole |
| 1 | `[65 GiB, 129 GiB)` | CXL-attached memory |

Two custom gem5 objects carry the contribution:

- **`CxlMemLink`** — a shared host-side CXL.mem bottleneck modelling M2S/S2M
  FIFOs, the `M2SReq` / `M2SRwD` / `S2MNDR` / `S2MDRS` message classes, 256 B
  flit packing with rollover, and fixed per-direction latency. Its
  `extra_data_slots` parameter *is* InMem: metadata rides inside the existing
  CXL transaction.
- **`IntegrityMemLink`** — conventional confidentiality+integrity, where each
  protected access issues a **separate hidden MAC request** below the guest
  cache hierarchy. This is the baseline InMem is measured against.

The five variants map to Figure 4 as:

| Variant | AES | Hidden MAC | Extra CXL slots | L3 | Paper label |
| --- | --- | --- | --- | --- | --- |
| `baseline` | 0 ns | off | 0 | 2 MiB/16 | unprotected |
| `aes` | 40 ns | off | 0 | 2 MiB/16 | **C** |
| `aes_mac` | 40 ns | **on** | 0 | 2 MiB/16 | **C+I** |
| `inmem` | 40 ns | off | **1** | 2 MiB/16 | **InMem** |
| `inmem_low` | 40 ns | off | **1** | 1792 KiB/14 | **InMem(Resize)** |

`inmem_low` encodes the paper's 12.5 % effective LLC loss from storing one
8 B MAC per 64 B line (2048 → 1792 KiB).

### 1.1 Scope: this is a performance model, not a security implementation

Worth stating plainly, because the framing invites misreading. Grepping the
custom objects and `mem_ctrl.cc` finds **no security mechanism at all**:

| Paper claim | § | Implemented? |
|---|---|---|
| `MAC_old`/`MAC_new` compare-and-swap in the ECC chip | 4.1–4.2 | **No** |
| MAC computation (keyed hash `H_k`) | 2 | **No** |
| Encryption / AES | 4 | **Timing only** — an additive constant |
| Transaction counter `C_t` | 4.1 | **No** |
| 3-phase initialisation protocol | 4.3 | **No** |
| Per-device CRC / pin-failure tolerance | 4.5 | **No** |
| CXL flit extension carrying MAC slots | 4.4.2 | **Yes** |
| C+I as separate hidden MAC transactions | 5.1 | **Yes** (timing) |

This is a normal and legitimate scope for an architecture paper — Figure 4 is
a *cost* result and cost is what is modelled. But results must be described
as "the performance cost of InMem's metadata transport", never as "InMem
verified". The security argument in the paper is analytical, and this
infrastructure cannot test it: there is no MAC state to attack.

---

## 2. Experimental setup

| | |
|---|---|
| Host | 24-core x86-64, 30 GB RAM + 8 GB swap, Ubuntu 24.04.4 |
| Privileges | **none** — no root, no sudo, no `/dev/kvm` |
| Simulator | gem5 25.1.0.0, `build/X86/gem5.opt`, Ruby MESI_Three_Level |
| Guest | Ubuntu 24.04, kernel 6.8.0-52, 16 GiB (see §3.3) |
| Workload | GAPBS-style `pr_spmv`, scale 16, 1 trial, 1 core, OMP 1 |
| Graph | 65,536 vertices / 1,048,461 directed edges (~6 MB working set) |
| Placement | `numactl --cpunodebind=0 --interleave=0,1` |
| ROI | switch to O3, 20M-instruction warmup, then measure |

Overhead is reported the paper's way:
`(IPC_baseline / IPC_variant − 1) × 100`.

---

## 3. Blockers encountered, and how they were resolved

None of these are documented in the artifact. All were solved without
administrative privileges.

### 3.1 Toolchain

`scons` and `m4` absent; a conda Python ahead of the system Python on `PATH`
caused configuration to fail with *"Can't find a working Python
installation"* because `libpython3.13.so` was not on the loader path.
Resolved by `pip install scons`, `conda install -c conda-forge m4`, and
forcing the system Python 3.12 to the front of `PATH`. `protoc` was
deliberately kept off `PATH` so the binary would not acquire a runtime
dependency on conda's `libprotobuf`.

### 3.2 Missing guest disk image

Configs require `~/.cache/gem5/x86-ubuntu-24.04-numactl.img`, which is
neither in the repo nor an official gem5 resource, and has no build recipe.

We found it is the **stock gem5 `x86-ubuntu-24.04` image plus one binary**.
Everything else the guest scripts need — `g++`, `make`, `libgomp`,
`libnuma.so.1`, `gem5-bridge`/`m5` — is already present; only the 36 KB
`/usr/bin/numactl` is missing. Since the host is also Ubuntu 24.04, its
`numactl` is ABI-compatible and can be injected with `debugfs`, no loop
mount and no root:

```sh
dd if=img of=part2.img bs=4M iflag=skip_bytes,count_bytes \
   skip=2097152 count=4291821568
debugfs -w part2.img <<'EOF'
cd /usr/bin
write /usr/bin/numactl numactl
sif numactl mode 0100755
quit
EOF
e2fsck -fn part2.img
dd if=part2.img of=img bs=4M oflag=seek_bytes seek=2097152 conv=notrunc
```

Note the ext4 root is GPT **partition 2** (offset 2,097,152); partition 1 is
a 1 MB BIOS-boot stub, despite the configs specifying `root_partition="1"`.
That is gem5's own indexing convention, not an error.

### 3.3 No KVM, and a 129 GiB guest on a 30 GB host

Every config hardcodes `CPUTypes.KVM` and `requires(kvm_required=True)`. We
added `--fastforward-cpu {kvm,atomic,timing}`, defaulting to `kvm`.
(`atomic` was measured and is **not** faster — Ruby dominates.)

The 129 GiB guest map is then refused outright by Linux heuristic overcommit
(`vm.overcommit_memory=0`) on a host with 37 GB of RAM+swap. We added
`--mmap-noreserve`, which sets `System.mmap_using_noreserve`.

That works but costs ~19 GB resident. We additionally added
`--small-memory`, a `TwoTierMemory` subclass shrinking the guest to 16 GiB
(node0 3+5 GiB, node1 8 GiB) while **inheriting channel counts (16/4),
interleaving granularity, DRAM timings and the shared `CxlMemLink`
unchanged**. Bandwidth and latency behaviour is therefore identical; only
capacity shrinks. Host RSS during boot drops from ~19 GB to ~2.5 GB.

### 3.4 Boot cost, and the checkpoint

Without KVM every guest instruction is simulated. We measured
**~25 minutes of wall-clock per simulated second** (`hostTickRate`
661,228,255 ticks/s). A full Ubuntu 24.04 + systemd boot took **~9 h 10 m**.

To pay that once, we added `--checkpoint-save` / `--checkpoint-restore`. The
checkpoint is taken when `after_boot.sh` starts — *before* the benchmark —
and each restoring run supplies its own readfile, so **one checkpoint is
workload-agnostic** and serves every variant, kernel and scale.

### 3.5 The Ruby restore deadlock

Restoring that checkpoint **deadlocks**. The failure is insidious: gem5 runs
at 99.8 % CPU with no console output, looking entirely healthy. An
intermediate stats dump (`kill -USR1`, which gem5 installs as
`dumpStatsHandler`) reveals the truth:

```
board.processor.start.core.numCycles              41,928,191,286
board.processor.start.core...commitStats0.numInsts             0
cpi                                                          inf
mmu.itb.exAccesses                                             1
```

and in Ruby:

```
L0Cache_Controller.Ifetch                     1
L1Cache_Controller.Load                       1
m_outstandReqHistSeqr::total                  1     (never completes)
network.routers1.port_buffers6.m_stall_time 1904
memory controller activity                 none
```

Exactly one instruction fetch entered Ruby, stalled in the interconnect, and
never reached memory.

**Root cause.** `RubySystem::unserialize` reads a cache trace (67.7 MB here)
and sets `m_warmup_enabled = true`; `startup()` replays that trace to
repopulate the caches, and the replay deadlocks on its first request. gem5's
`Ruby memory writeback is experimental. Continuing simulation afterwards may
not always work as intended.` warning, emitted at *save* time, is a genuine
warning.

**Fix.** That same warning tells us dirty lines were written back to memory
during the checkpoint drain, so main memory is already coherent and the
cache trace is an optimisation rather than a correctness requirement.
Zeroing the trace size makes warmup a no-op:

```sh
sed -i 's/^cache_trace_size=[0-9]*$/cache_trace_size=0/' ckpt/m5.cpt
```

Committed instructions went from 0 to 35.7 million immediately. Ruby starts
cold, which is harmless here: the measured region is preceded by a 20M
warmup, so caches re-warm under each variant's own configuration rather than
inheriting state captured under a different one.

A useful side effect: with no saved cache state, **one checkpoint restores
correctly into different cache configurations**. `inmem_low` runs a
1792 KiB/14 L3 against a checkpoint captured at 2 MiB/16 without complaint,
so a single boot can fund cache-size sweeps as well as variant sweeps.

### 3.6 In-guest compilation

`guest_gapbs_ipc.sh` compiles the benchmark inside the guest on every point.
That compile takes **0.993 s natively**; under a detailed CPU at ~350 KIPS it
becomes **≈2.3 h per point**. Under KVM it is free, which is why the original
design does it in-guest.

We added `--prebuilt-benchmark`, which gzips and base64-encodes a
host-built static binary into the readfile; the guest decodes it and the
guest script skips the compile. Verified byte-identical (2,211,856 bytes).
Honest accounting: this trades ~2.3 h of compilation for **~20 min of
decode**, not for zero.

---

## 4. Results

All five variants, scale-16 `pr_spmv`, one complete trial each.

| Variant | Paper label | Instructions | Cycles | IPC | Overhead | Paper range |
|---|---|---:|---:|---:|---:|---|
| `baseline` | unprotected | 25,714,571 | 92,701,343 | 0.277392 | — | — |
| `aes` | **C** | 25,820,507 | 116,165,490 | 0.222273 | **24.80 %** | ~23 % |
| `inmem` | **InMem** | 25,820,507 | 116,160,054 | 0.222284 | **24.79 %** | ~23–25 % ✓ |
| `inmem_low` | **InMem(Resize)** | 25,874,125 | 118,543,972 | 0.218266 | **27.09 %** | ~25–28 % ✓ |
| `aes_mac` | **C+I** | 25,828,716 | 118,945,714 | 0.217147 | **27.74 %** | 25–28 % ✓ |

**Both of the paper's claims reproduce.**

1. **InMem matches confidentiality-only cost.** 24.79 % vs 24.80 % — within
   0.01 pp of `aes`, and **2.95 pp better than C+I**, while providing a
   freshness guarantee C+I does not.
2. **InMem(Resize) surrenders that gain but still does not lose to C+I.**
   The 12.5 % LLC reduction costs +2.30 pp, landing at 27.09 % — still
   **0.65 pp ahead of C+I**. This matches the paper's own wording: *"Although
   this gain disappears for InMem(Resize), we note that it still has stronger
   security guarantee compared to C+I without losing performance."*

### 4.1 Validity checks

- Instruction counts agree within **0.62 %** across all five points
  (25.71M–25.87M). Each executes one complete trial on an identical graph,
  so the IPC differences are purely timing.
- `aes_mac` shows non-zero `integrityMacReadReqs` (14,925 / 825 on different
  links) — the C+I hardware is doing work, not merely configured.
- Every point's `config.ini` contains exactly **1** `CxlMemLink`;
  `IntegrityMemLink` count is **36** for `aes_mac` (one per memory
  controller) and **0** elsewhere.
- Per-point configuration was verified from `step16_point.json` before any
  number was trusted.
- All five restored from the same checkpoint.

---

## 5. Threats to validity

### 5.1 Deviations from the paper

None of these favour the result.

| Deviation | Paper | Here | Effect |
|---|---|---|---|
| Graph scale | 19 | 16 | Smaller working set; still ~6 MB vs a 2 MiB L3, so memory is genuinely exercised |
| Guest memory | 129 GiB | 16 GiB | Channel counts, interleaving and DRAM timings unchanged, so bandwidth/latency behaviour identical |
| Fast-forward | KVM | TimingSimpleCPU | Does not touch the measured ROI |
| Ruby caches at restore | n/a | cold | Followed by a 20M warmup |

Scale 16 was chosen because graph *generation* happens pre-ROI under the slow
fast-forward CPU, making scale 19 prohibitively expensive without KVM.
Because all five variants share an identical workload, the overhead *ratios*
remain meaningful; only absolute IPC shifts.

### 5.2 The CXL link is unsaturated — the most important caveat

`inmem` and `aes` differ by 5,436 cycles out of 116M (0.005 %). This is not a
misconfiguration: `extra_data_slots=1` is confirmed on the link object and
`dataSlots()` is genuinely consumed by the packer. The cause is structural:

```
aes    m2sPackets 248006  m2sFlits 246856  m2sSerializationTicks 952343040
inmem  m2sPackets 248006  m2sFlits 246847  m2sSerializationTicks 952343040
```

Packets ≈ flits — about **one flit per message** — and serialization ticks
are bit-identical. A 256 B flit holds 15 slots; a 64 B response needs 5
(1 header + 4 data), or 6 with InMem. Both fit the *same* flit, so no
additional flit is emitted.

Consequently:

- The **InMem vs C+I** comparison is sound. C+I's extra transactions reach
  the memory controllers and cost a measured 2.95 pp.
- InMem's **own slot overhead is not exercised**. Under a saturated link —
  the regime of the paper's Figure 3 — densely packed flits have no slack and
  the extra slot would add flits and serialization time.

Figure 4 alone should therefore not be cited as evidence that InMem's link
overhead is negligible. The relevant figure is the paper's §4.4.2 estimate of
11.5–20 %, which we independently corroborate below.

### 5.3 C+I is modelled optimistically

`IntegrityMemLink::makeMacPacket` issues the hidden MAC at
`data_pkt->getAddr()` — the *data's own address* — so it lands in the same
DRAM bank and row as the data it accompanies and usually hits an open row
buffer. A real hidden MAC region would sit elsewhere and pay far more
activate/precharge cycles.

The measured 27.74 % is therefore a **lower bound** on true C+I cost, which
makes the measured InMem advantage conservative rather than flattered.

---

## 6. Independent corroboration of the §4.4.2 link-overhead estimate

From `cxl_mem_link.cc:267`:

```cpp
dataSlots(pkt) = max(1, (bytes + 15) / 16) + extraDataSlots
```

with 15 slots per 256 B flit (`cxl_mem_link.cc:773`). For a 64 B line,
`ceil(64/16) = 4` data slots, rising to 5 with `extraDataSlots=1`:

| Operation | Baseline slots | InMem slots | Δ |
|---|---|---|---|
| Read: `M2SReq`(1) + `S2MDRS`(1 hdr + 4 data) | 6 | 7 | +16.7 % |
| Write: `M2SRwD`(1 hdr + 4 data) + `S2MNDR`(1) | 6 | 7 | +16.7 % |

**+16.7 % sits inside the paper's stated 11.5 %–>20 % range**, and the
one-extra-slot model matches §4.4.2 exactly: a write carries
`MAC_old`+`MAC_new` = 2×8 B = 16 B = precisely one slot; a read carries a
single 8 B MAC that still rounds up to the 16 B slot granularity.

---

## 7. Two defects in the artifact that silently corrupt results

**The Step 16 config script defaults L3 to 60 MiB/20-way.** The runner script
passes 2 MiB/16 explicitly and the paper reports 2 MiB, so sweeps are correct
— but the step README documents 60 MiB and its own "Config Smoke" example
invokes the config script *directly*, where the 60 MiB default applies. That
silently simulates a **30× larger LLC**. Corroboration that 2 MiB is intended:
the runner hardcodes 1792 KiB/14 for `inmem_low`, exactly 12.5 % below
2048 KiB; against 60 MiB the equivalent would be 52.5 MiB.

**Small graph scales are cache-resident.** Scale 14 (16,384 vertices) is a
~1–2 MB working set against a 2 MiB L3. Since all five variants differ *only*
in memory-side behaviour, a scale-14 sweep reports ~0 % overhead for
everything and looks like a clean, successful run. Scale 16 is the practical
floor.

---

## 8. Cost

| Phase | Wall-clock |
|---|---|
| gem5 build | ~25 min |
| Disk image construction | ~10 min |
| **Boot + checkpoint (once)** | **~9 h 10 m** |
| Per variant point | ~55 min |
| Five variants | ~4 h 35 m |

Only ~8 % of each point is actual measurement (~5 min); the readfile decode
dominates at ~20 min. The best remaining optimisation is injecting the
benchmark into the disk image *before* checkpointing, removing the decode
entirely.

**With `/dev/kvm` the 9-hour boot becomes 1–2 minutes.** That single
permission is worth more than every optimisation described here.

---

## 9. Conclusion

Figure 4 of the InMem paper reproduces on commodity hardware without
virtualization support. All five configurations land within the paper's
stated ranges, and both quantitative claims hold: InMem delivers freshness at
confidentiality-only cost and beats C+I by 2.95 pp, while InMem(Resize)
returns that gain to the LLC reduction yet still edges C+I by 0.65 pp.

The reproduction required solving six undocumented environment blockers, of
which the Ruby checkpoint-restore deadlock is the one most likely to stop
another team: it presents as a healthy run and is invisible without an
intermediate stats dump.

Two qualifications should accompany any citation of these numbers. The
simulator models the *cost of metadata transport*, not the security mechanism
— there is no MAC comparison, no keyed hash, and no initialisation protocol
in the code. And in the 1-core configuration of Figure 4 the CXL link is
unsaturated, so InMem's own extra-slot overhead is not exercised; the
paper's Figure 3 regime is where that cost would appear.

---

## Appendix A — reproducing this report

See `README.md` §9 for the complete validated recipe, §8 for the pitfalls,
and §7 for the no-root workarounds. Raw results:
`artifacts/figures/gapbs_interleave_ipc/gapbs_ipc_results.csv`.
