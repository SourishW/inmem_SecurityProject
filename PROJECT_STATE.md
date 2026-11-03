# Project state — what exists, and how it works

Orientation document for `SourishW/inmem_SecurityProject`.
Last updated 2026-11-03.

Three documents, different jobs:

| Document | Answers |
|---|---|
| `README.md` | *How do I run this?* — setup, commands, recipes, pitfalls |
| `REPRODUCTION_REPORT.md` | *What did we find?* — results, methodology, validity |
| **`PROJECT_STATE.md`** (this) | *What exists and how does it fit together?* |

Upstream project docs (`AGENTS.md`, `HANDOFF.md`) describe the original
authors' design rules and still apply.

---

## 1. Status

**Figure 4 of the InMem paper is reproduced.** All five variants measured on
a host with no root and no `/dev/kvm`; every bar lands in the paper's stated
range.

| Variant | Paper label | IPC | Overhead | Paper |
|---|---|---:|---:|---|
| `baseline` | unprotected | 0.277392 | — | — |
| `aes` | **C** | 0.222273 | 24.80 % | ~23 % |
| `inmem` | **InMem** | 0.222284 | 24.79 % | ~23–25 % |
| `inmem_low` | **InMem(Resize)** | 0.218266 | 27.09 % | ~25–28 % |
| `aes_mac` | **C+I** | 0.217147 | 27.74 % | 25–28 % |

Pushed to `origin/master` as `459c762` (README + enabling flags) and
`a0fad5d` (report + results CSV). Working tree clean, in sync.

---

## 2. How the whole thing works

### 2.1 What is being simulated

A two-tier x86 NUMA machine where the guest OS sees both tiers as ordinary
NUMA nodes, so stock Linux and stock binaries exercise both without
modification:

```
          guest physical address space
  0 ────────── 3GiB ── 4GiB ──────────── 65GiB ─────────── 129GiB
  │  node0 low      │PCI│   node0 high        │   node1          │
  │  local DDR5     │hole│  local DDR5        │   CXL-attached   │
  └─────────────────┴───┴────────────────────┴──────────────────┘
                                               ▲
                                    all traffic crosses ONE
                                    shared CxlMemLink
```

`numactl --interleave=0,1` spreads the benchmark's pages across both, so
roughly half of all memory traffic crosses the CXL link.

The paper's question is: **what does it cost to protect that link?** Three
answers are modelled, and that is exactly what the five variants are:

| Variant | How metadata is paid for |
|---|---|
| `baseline` | nothing — unprotected |
| `aes` | encryption only: a fixed 40 ns added at every memory controller |
| `aes_mac` | **C+I** — each protected access issues a *second, separate* hidden MAC transaction |
| `inmem` | **InMem** — metadata rides *inside* the existing CXL message as one extra 16 B slot |
| `inmem_low` | InMem, plus a 12.5 % smaller L3 to model the MAC cache cost |

InMem's claim is that paying with a slot beats paying with a transaction.

### 2.2 The two objects that carry the contribution

Both live in the gem5 fork (submodule, branch `stable`), not in this repo:

- **`gem5/src/mem/cxl_mem_link.{cc,hh}`** — the shared CXL.mem bottleneck.
  Models M2S/S2M FIFOs, the four message classes, 256 B flit packing with
  rollover, fixed per-direction latency. The parameter `extra_data_slots`
  **is** InMem.
- **`gem5/src/mem/integrity_mem_link.{cc,hh}`** — the C+I model. Pairs every
  protected read/write with a hidden 8 B MAC request issued below the guest
  cache hierarchy.

The whole fork is 9 commits, +3581/−43 over gem5 v25.1.0.0, across 26 files.

### 2.3 What one measurement run actually does

```
  gem5 starts
      │
      ├─ restore checkpoint  ............  post-boot Linux state, ~1 min
      │
      ├─ guest resumes inside after_boot.sh
      │     ├─ gem5-bridge readfile .....  pulls 1.2MB script from host
      │     ├─ base64 -d | gzip -d ......  materialises the benchmark, ~20 min
      │     └─ disables NUMA balancing
      │
      ├─ guest_gapbs_ipc.sh
      │     ├─ sees prebuilt binary, skips the compile
      │     └─ numactl --cpunodebind=0 --interleave=0,1 ./gapbs_kernel_roi
      │
      ├─ benchmark generates a scale-16 graph  ............  ~10 min
      │     65,536 vertices / 1,048,461 edges  (~6MB working set)
      │
      ├─ benchmark calls `gem5-bridge hypercall 4`  →  ROI BEGINS
      │     ├─ processor switches TimingSimpleCPU → O3
      │     ├─ stats reset
      │     ├─ 20M instruction warmup  ...................  ~5 min
      │     ├─ stats reset again
      │     └─ MEASURED WINDOW  ..........................  ~5 min
      │
      └─ `gem5-bridge hypercall 3` → dump stats, exit
```

Roughly 55 min per point, of which only ~8 % is measurement. IPC is read
from `board.processor.switch.core.*` — the *switched-to* O3 core — so if
those counters are absent, the ROI never happened and the number is
meaningless rather than merely noisy.

### 2.4 Why the checkpoint exists

Without KVM, gem5 must simulate every guest instruction. Measured rate:
**~25 minutes of wall-clock per simulated second**. A full Ubuntu 24.04 boot
costs **~9 hours**.

So boot is done **once** and snapshotted at the moment `after_boot.sh`
starts — *before* the benchmark runs. Each later run restores that snapshot
and supplies its own readfile, which makes the checkpoint
**workload-agnostic**: one 9-hour boot serves every variant, kernel and
graph scale. Because Ruby is restored cold (§2.5), it also serves different
*cache configurations* — `inmem_low` runs a 1792 KiB L3 against a checkpoint
captured at 2 MiB.

### 2.5 The one non-obvious thing: the Ruby warmup must be disabled

Restoring the checkpoint as-is **deadlocks**. `RubySystem::unserialize`
replays a cache trace to repopulate the caches, and that replay hangs on its
first request. The symptom is brutal to diagnose: gem5 sits at 99.8 % CPU
with no output, looking perfectly healthy, while committing **zero**
instructions.

Ruby writes dirty lines back to memory during the checkpoint drain, so main
memory is already coherent and the trace is an optimisation, not a
correctness requirement. Zeroing it makes warmup a no-op:

```sh
sed -i 's/^cache_trace_size=[0-9]*$/cache_trace_size=0/' ckpt/m5.cpt
```

**Always restore from `ckpt_nowarmup`, never from `ckpt_small_afterboot`.**

---

## 3. What we added, and why

Five flags on `step_16_gapbs_interleave_ipc/scripts/x86_gapbs_interleave_ipc.py`.
**Every one defaults to the pre-existing behaviour**, so a KVM host running
the original command is completely unaffected.

| Flag | Default | Why it exists |
|---|---|---|
| `--fastforward-cpu {kvm,atomic,timing}` | `kvm` | Configs hardcoded `CPUTypes.KVM`; no `/dev/kvm` here. `atomic` was measured and is **not** faster — Ruby dominates. |
| `--mmap-noreserve` | off | Linux heuristic overcommit refuses a 129 GiB mapping on a 37 GB RAM+swap host. Sets `System.mmap_using_noreserve`. |
| `--small-memory` | off | Shrinks the guest to 16 GiB. **Channel counts (16/4), interleaving and DRAM timings are inherited unchanged**, so bandwidth/latency behaviour is identical; only capacity shrinks. Host RSS 19 GB → 2.5 GB. |
| `--checkpoint-save` / `--checkpoint-restore` | off | Amortise the 9-hour boot. |
| `--prebuilt-benchmark PATH` | off | The in-guest compile costs ~1 s natively but **~2.3 h** under a detailed CPU. Ships a host-built static binary through the readfile instead (~20 min decode). |

Plus one change to `guest_gapbs_ipc.sh`: skip the compile when a prebuilt
binary is already present, otherwise fall back to the original path.

---

## 4. Where everything lives

### In the repo (pushed)

```
README.md                   how to run it; §7 workarounds, §8 pitfalls, §9 recipe
REPRODUCTION_REPORT.md      the findings, methodology, threats to validity
PROJECT_STATE.md            this file
artifacts/figures/gapbs_interleave_ipc/gapbs_ipc_results.csv    the 5 results
step_16_.../scripts/x86_gapbs_interleave_ipc.py   the 5 new flags
step_16_.../scripts/guest_gapbs_ipc.sh            prebuilt-binary skip
gem5/                       submodule → jaeyoung-p/gem5_25.1.0.0 @ be8d007
```

### On this machine only (not in git, not reproducible cheaply)

```
~/.cache/gem5/x86-ubuntu-24.04-numactl.img   4.9GB  guest image (stock + numactl)
/home/ssw969/InMem/ckpt_nowarmup             141MB  ← USE THIS ONE
/home/ssw969/InMem/ckpt_small_afterboot      141MB  original (deadlocks on restore)
/home/ssw969/InMem/ckpt_small_afterboot.bak  141MB  backup
/home/ssw969/InMem/prebuilt/                        static pr_spmv, pr, bc binaries
/home/ssw969/InMem/PROGRESS.md                      full chronological work log
/home/ssw969/InMem/watchdog_gem5.sh                 shared-machine RAM/disk guard
/home/ssw969/InMem/run_remaining_variants.sh        sequential variant driver
```

**The checkpoints are the expensive asset** — 9 hours each to regenerate.
They are gitignored and exist nowhere else.

### Run outputs (gitignored, preserved)

```
step_16_.../artifacts/m5out_variants/              the 5 measured points
step_16_.../artifacts/m5out_variants_FAILED_rubywarmup/   the deadlocked attempt
step_16_.../artifacts/m5out_bootckpt_small/        the 9-hour boot
step_16_.../artifacts/m5out_bootckpt/              earlier 129GiB attempt
step_16_.../artifacts/m5out_noKVM_timing/          first timing probe
```

---

## 5. Caveats that must travel with the numbers

**The simulator models cost, not security.** No MAC comparison, no keyed
hash, no transaction counter, no initialisation protocol, no CRC. `aes` is a
fixed additive latency; nothing is encrypted. Results are "the performance
cost of InMem's metadata transport", never "InMem verified". This matters
for a repo named `inmem_SecurityProject`: the security claims **cannot** be
tested with this infrastructure as it stands.

**The CXL link is unsaturated at 1 core.** `inmem` and `aes` differ by
0.005 % because packets ≈ flits — a 64 B response needs 5 slots, 6 with
InMem, and both fit the *same* 256 B flit, so the extra slot is free here.
Figure 4 soundly demonstrates InMem **vs C+I**, but does not exercise
InMem's own link overhead. Use the Step 12/14 bandwidth sweep, or raise core
count, to stress that.

**C+I is modelled optimistically.** Its hidden MAC is issued at the data's
own address, so it usually hits an open DRAM row where a real hidden MAC
region would miss. Measured C+I cost is a lower bound, making the InMem
advantage conservative.

**Deviations from the paper**: scale 16 not 19; 16 GiB guest not 129 GiB;
non-KVM fast-forward (which never touches the measured ROI). None favour the
result.

---

## 6. Traps in the artifact itself

**The config script defaults L3 to 60 MiB/20-way** while the paper and the
runner use 2 MiB/16. Driving Step 16 by calling the config script directly —
as the step README's own smoke example does — silently simulates a **30×
larger LLC**. Always go through `run_gapbs_ipc_variants.sh`.

**Small graph scales are cache-resident.** Scale 14 is a ~1–2 MB working set
against a 2 MiB L3. Since all five variants differ *only* in memory-side
behaviour, a scale-14 sweep reports ~0 % overhead for everything and looks
like a clean, successful run. Scale 16 is the floor.

---

## 7. Open items

### Security

**Rotate `~/.ssh/rish`.** It sat at mode 0775 — world-readable and
group-writable — on a multi-user machine from Jul 2025 until 2026-11-03.
It is 600 now and was registered on GitHub to unblock the push, but it
should be considered potentially exposed. GitHub showed it "Never used"
immediately before the push, which is weak evidence nobody else had it.
Check `github.com/settings/keys` last-used and
`github.com/settings/security-log`, then generate a replacement and delete
the old one.

**Home directory setgid is still off.** `chmod g-w ~` also cleared setgid, so
new files under `~` no longer inherit the `lab` group. Restore with
`chmod g+s ~` → `drwxr-sr-x`, which keeps group-write off (sshd requires
that) while restoring inheritance.

### Experiments

- **Saturate the CXL link** — the Step 12/14 bandwidth-vs-latency sweep, or
  `NUM_CORES=4`. This is the experiment that would actually measure InMem's
  slot overhead, which Figure 4 does not.
- **Other kernels** — `bc` and `pr` are in the paper; static binaries are
  already built in `~/InMem/prebuilt/`.
- **Scale 19** — matches the paper, but graph generation happens pre-ROI
  under the slow CPU, so it is expensive without KVM.

### Infrastructure

- **Get `/dev/kvm`.** One permission turns a 9-hour boot into 1–2 minutes
  and makes everything above cheap. Worth more than any optimisation here.
- **Inject the benchmark into the disk image before checkpointing.** Removes
  the ~20 min readfile decode, the single largest remaining cost per point.

---

## 8. Diagnosing a stuck run

`kill -USR1 <gem5-pid>` triggers an intermediate stats dump — the only way
to see inside a running simulation. Then read `stats.txt`:

| Symptom | Meaning |
|---|---|
| `numInsts` 0, large `numCycles`, `cpi = inf` | CPU stalled, not slow. Check Ruby `m_outstandReqHistSeqr::total` and network `m_stall_time` — a single never-completing request is the warmup deadlock (§2.5). |
| No `board.processor.switch.*` counters | The ROI switch never happened; IPC is meaningless. |
| Guest console silent after restore | Normal for ~20 min — the readfile decode produces no output. |
| Kernel `[ N.NNN]` timestamp frozen | Normal once systemd takes over; its `[ OK ]` lines carry no timestamp. Count units instead. |

A restore prints **no banner**. To distinguish it from a fresh boot, look for
`PowerState: Already in the requested power state` (restore only), or the
absence of kernel printk.
