# Step 17 journal (newest last)

## 2026-12-01

**01:14** Plan agreed: ~10–12 h budget, server reboot announced for 07:45 CST. Measured cost per Step 16 point:
54–57 min, peak RSS ~19 GB (ssw969's watchdog log), 21 MB output. So: one gem5 at a time, ~6 points before the
reboot, ~3 after. Priorities (P0): B3, B4/B6 (trees), B7; B0–B2/InMem reuse the Nov-3 PR-SPMV points.

**01:20** B3 latency: no source supports a specific MAC-verify latency (TDX whitepaper, Synergy, SecDDR give no
number; Toleo's simulator models the MAC as extra AES-engine occupancy with no added fixed latency; the InMem
report adds none). Decision: B3 main configuration = C (0 ns), plus a measured +10 ns sensitivity point
(variant `tdx_ci_v10`). The "5 ns" floated earlier was an unsourced placeholder and is not used.

**01:31** KVM: `/dev/kvm` exists (kvm_intel loaded) but this account cannot open it (root:kvm 0660, ACL only
for gdm, kvm group empty). Consequence: Step 12 / Fig 3 cannot be simulated; Fig 4 points stay at ~55 min.
Needs an admin to add the account to the `kvm` group.

**01:33** Driver launched in tmux session `step17`. Point 1 (pr_spmv baseline) started, MemAvailable 25.0 GB,
/home free 26.5 GB.

**01:35** Verified the run writes nothing outside the repo: GEM5_RESOURCE_DIR and TMPDIR redirected into
`artifacts/`; only outside writes since launch are VS Code Copilot's own cache (not ours) and tmux's control
socket in /tmp (unavoidable for tmux; noted).

**01:36** matplotlib installed into the repo's `tools/venv` with `--no-cache-dir` (system Python lacks it);
`make_figures.py` re-execs under that venv with MPLCONFIGDIR inside the repo.

**01:38** Analytical tree model (`scripts/tree_model.py`) calibrated on the PR-SPMV points:
m = 18.2 misses/kinst, ΔCPI = 0.0224 per ns added to every miss (from B1), 5.24 cycles per extra overlapped
request (from B2). First version's pessimistic bound assumed every metadata fetch, the counter included,
serialised after the data → up to 900 % at 4 TiB, unrealistic because the counter address is known up front.
Revised: counter in parallel, uncached tree levels serial (SGX-MEE-style worst case). Scale-16 result:
B5/B6 = 24.8 % (= C: metadata fits the 128 KiB cache), B4 = 27.7 % (counter misses, tree cached → traffic only).

**01:40** Fig 3 stand-in `scripts/fig3_model.py` (ANALYTICAL; Step 12 needs KVM): bottleneck capacity per variant
from the CXL model's parameters + M/D/1 wait. Knees: CXL/C/B3 48.4 GiB/s (DRAM-bound), InMem (= B7 for reads)
46.6 GiB/s (link-bound, +1 slot), B2 24.2 GiB/s (2 DRAM ops/access), local 203 GiB/s. A ×64 queue-depth fudge
factor used in the first draft (to soften the knee) was removed as unjustified: only knee locations are meaningful.

**01:42** Verified done-detection (`board.processor.switch` in stats.txt + status 0) against ssw969's completed
Nov-3 `aes` point: 887 matching lines, IPC 0.222273. Point 1 is in the guest's benchmark-decode phase
(gem5 ~19 GB RSS, MemAvailable 6.1 GB, above the 2 GB kill line).

**02:50** Point 1 (pr_spmv baseline) finished in 54 min, IPC 0.277392 = Nov-3 value exactly (rel. diff +0.0000 %):
our gem5 build reproduces the original Fig 4 baseline. Peak memory fine (MemAvailable never below ~6 GB).

**02:51** BUG found and fixed: the driver never logged DONE because the runner had started a *second* point
(pr_spmv `aes`). Cause: `write_status` read the queue with `while read -r k v` without `local`, and bash's dynamic
scoping let it overwrite `run_point`'s `k`/`v`, so the runner was launched with `VARIANTS=""` and fell back to its
default list (all 5 PR-SPMV variants, ~4.5 h of duplicates of the Nov-3 data). Guards were unaffected (they use
the point directory computed before the clobber). Action: stopped driver/runner/gem5 by PID; moved the 24-min
partial `aes_pr_spmv_g16_n1` to `artifacts/attempts/…__stray_duplicate_killed` (kept); renamed its log to
`logs/runner_pr_spmv_ALLDEFAULT_bug.log`; added `local k v` in `write_status` plus a check in `run_point` that
refuses to launch with an empty kernel/variant. Restarted at 02:52.

**02:52** Queue reorder: with ~4 points left before the 07:45 reboot, `bc inmem` now runs before `bc aes_mac`, so
the BC group shows B0/C/InMem before the reboot (B2 on BC right after). Expected pre-reboot points: pr_spmv
tdx_ci_v10 (~03:46), bc baseline (~04:40), bc aes (~05:35), bc inmem (~06:30); the reboot guard then stops.

**03:46** pr_spmv tdx_ci_v10 (B3, +10 ns MAC verify) DONE in 53 min: IPC 0.210342 → 31.88 % overhead (C: 24.80 %).
Consistent with the tree model's latency calibration (ΔCPI ≈ 0.0224/ns × 10 ns on C's CPI 4.499 → 31.9 %).
Figures regenerated 03:45. bc baseline started 03:45:32.
Known cosmetic issue: logged `peak_rss` (2 MB) is the `timeout` wrapper's RSS, because `pgrep -f "gem5.opt --outdir=…"`
also matches the wrapper's command line and `head -1` takes it. The memory guard itself uses MemAvailable (min 6.5 GB
this point) and is unaffected. Not editing driver.sh while it runs; fix at the reboot stop.

**04:37** bc baseline DONE in 50 min: IPC 0.199155. bc aes started 04:36:25.
BUG fixed in `tree_model.py`: with only the BC *baseline* measured, `calib()` fell back to PR-SPMV's C/B2 for the
other inputs and mixed kernels (BC CPI_B0 with PR-SPMV CPI_C) → negative BC tree estimates (−8…−10 %) were in the
04:36 figures. Now B0 and C must both come from the kernel itself; only c_req/w (B2 vs C) may fall back to
PR-SPMV, computed entirely within PR-SPMV (recorded in tree_estimates_details.json `fallback`). PR-SPMV estimates
unchanged (27.68/24.8/24.8). BC tree bars reappear once bc aes is measured. Also moved the Fig 4 legend above the
axes (it hid the top of the B3 bar). Figures regenerated by hand 04:38 and visually checked.

**05:29** bc aes (C) DONE in 51 min: IPC 0.162474 → 22.58 % (PR-SPMV: 24.80 %). BC tree estimates now valid
(own B0/C; c_req, w from PR-SPMV B2 until bc aes_mac exists): B4 25.59 %, B5/B6 22.58 % (= C, metadata cached).
bc inmem started 05:28:27. Points take ~51 min (< 62 min budget), so bc aes_mac should still start ≈06:20 and finish
≈07:12, before the 07:40 reboot cutoff → full BC group (B0/C/InMem/B2) expected before the reboot.

**07:12** bc inmem (06:20, 51 min) and bc aes_mac (07:12, 51 min) DONE; REBOOT GUARD then stopped the driver
cleanly (next: pr baseline). 6/14 points done, no errors. Server rebooted 07:47.

**08:57** Post-reboot: inputs (ssw969 checkpoint, prebuilt binaries, gem5 resources) reachable; MemAvailable
23 GB, /home free 26 GB. Fixed the cosmetic peak_rss probe (pgrep pattern anchored to the gem5.opt binary so it no
longer matches the `timeout` wrapper). Driver restarted in tmux `step17` for the remaining 8 points (PR group,
inmem_low ×2, B3 on BC/PR); reboot guard now inactive. ETA ≈ 8 × 52 min → ~16:00.

**09:51** pr baseline DONE in 54 min: IPC 0.377335. peak_rss now logged correctly (18028 MB; probe fix works),
min MemAvailable 6.5 GB. pr aes started 09:51:18. PR tree estimates appear once pr aes is measured.

**10:20** User asked to add Toleo (B8) as an analytical estimate (option 1). Added `estimate_toleo` to
`tree_model.py` (parameters from the Toleo paper in baselines/papers, Table 3 and Sec. 4–7) and a Toleo bar to
`fig4_gapbs_overhead_with_tree_estimates.pdf` plus a band to the C2 plot. Bar = C + version-fetch traffic (MAC
always cached); whisker = B2 (every MAC fetched) + version traffic + exposed version latency (27.5 ns average per
version miss). Version miss prob. 0.83 from our 6 MiB footprint vs 256 TLB entries (paper: 98 % hits → ours
pessimistic). BC 24.96–40.77 %, PR-SPMV 27.26–44.41 %. No gem5 run needed, so queue.txt unchanged; the driver's
per-point regeneration picks it up automatically. ShieldCXL (B9) stays qualitative (no public code).

**10:40** User supplied the ShieldCXL paper (copied to `baselines/papers/B9_shieldcxl_taco25.pdf`) and asked for a
ShieldCXL estimate like Toleo's. Added `estimate_shieldcxl` to `tree_model.py`: CXL-only memory (+60 ns average
per miss on our interleaved system), dummy-flit factor 0.959 (paper Fig 12, high MPKI), Strict-CPU factor 0.925 /
0.955 (Sec. 6.6) for the whisker, device MAC as one extra DRAM access (whisker only). Two bars: no DRAM cache
(BC 63.1–79.6 %, PR-SPMV 68.9–85.9 %) and + 256 MB HBM cache (BC 27.8–37.0 %, PR-SPMV 30.1–39.5 %; the cache holds
the 6 MiB footprint). No-cache values agree with the paper's Fig 10 (~0.5–0.65× unsecure DDR at high MPKI).
Also fixed a figure bug: legend labels were attached only in the first kernel group, so B3 and InMem(Resize)
(pending on BC) were missing from the legend; labels now attach to each series' first drawn bar. Footnote
wrapped, C2 legend moved outside the axes. All four PDFs regenerated and checked visually. gem5 queue untouched.

**10:42** ROI-checkpoint mode implemented without touching the running queue. Measured where the time goes
(bc baseline): 3047 s wall = ~2500 s timing-CPU fast-forward post-boot → ROI + ~360 s 20M O3 warmup + 190 s
measured ROI (10.7M insts; the benchmark ends before the 100M cap, as in the Nov-3 runs). New files only:
`scripts/x86_gapbs_roi_ckpt.py` (patched copy of the Step 16 config: `--roi-checkpoint-save` saves at the ROI-begin
hypercall and exits; `--roi-checkpoint-restore` restores and runs the unchanged Step 16 ROI handler body one tick
later via a scheduled hypercall-6 exit), `scripts/roi_ckpt_driver.sh`, `scripts/roi_queue.txt` (empty). Step 16
files untouched. Config test: loads under gem5 and parses/validates its arguments (full run deferred so it never
competes with the queue for memory). Wrapper started in tmux `roickpt`; it blocks on driver.lock and will start
when the main queue finishes (~16:00): BC checkpoint (~45 min) → validate bc baseline/aes against the queue's IPC →
PR, PR-SPMV checkpoints. Scratch renders now go to artifacts/tmp (earlier PNG previews went to the Claude scratch
dir under /tmp, an outside-repo write; noted).

**10:49** pr aes (C) DONE in 56 min: IPC 0.307423 → 22.74 % (BC 22.58 %, PR-SPMV 24.80 %). PR model estimates now
on own B0/C (c_req, w still from PR-SPMV until pr aes_mac): B4 25.1 %, B5/B6 22.7 %, Toleo 24.8–40.3 %, ShieldCXL
63.6–79.6 % (no cache) / 28.0–36.7 % (HBM). pr inmem started 10:48:12. roickpt still waiting on driver.lock.

## 2026-12-01 11:52 — pr inmem done; queue paused for memory headroom
- pr inmem DONE in 63 min: IPC 0.307421, 22.74 % (≡ C, as for BC and PR-SPMV). peak_rss 17995 MB, min_mem 4983 MB.
- A separate `scons build/X86_MAC/gem5.opt -j4` (not started by step 17; started 11:10) is using memory and disk
  (/home free 26 → 20.9 GB). MemAvailable 17.3–19.4 GB < 21000 MB start threshold, so the driver is correctly waiting
  (up to 90 min, then SKIP). Not interfering with that build. If points are skipped, re-run the driver after the build ends.

## 2026-12-01 11:53 — headroom recovered
- The X86_MAC build ended ~11:52; MemAvailable back to 25.5 GB. pr aes_mac STARTED 11:52:58 (1 min wait only). /home free 20.0 GB.

## 2026-12-01 12:51 — Step 17 handed off to Step 19 (by user request, from another session); pr aes_mac lost
- 12:34 roickpt wrapper stopped (user request; superseded by step_19_mac_store/scripts/roi_driver.sh).
- 12:51:01 the Step 17 driver/tmux `step17` exited while pr aes_mac was ~58 min in (in its measured ROI); runner log
  ends "Terminated"; runs/aes_mac_pr_g16_n1 has no status.txt and an empty stats.txt → this point must be rerun
  (the driver will move it to attempts/ as "incomplete" on restart; nothing deleted).
- step_19 handoff_from_step17.sh then started tmux `step19`: `roi_driver.sh; step_17 driver.sh`, i.e. the remaining
  Step 17 queue (pr aes_mac, bc/pr inmem_low, bc/pr tdx_ci_v10) resumes automatically after Step 19.
- 9/14 points done and valid. Not restarting Step 17 myself (would compete with Step 19).

**12:34** User: stop `roickpt` for good (superseded by step_19_mac_store/scripts/roi_driver.sh, which saves the same ROI
checkpoints and validates against this step's full-flow runs); after the current point, hand the machine to Step 19
and run the rest of this queue after it. `roickpt` tmux killed (it was only waiting on driver.lock; nothing run).
Hand-off watcher: step_19_mac_store/scripts/handoff_from_step17.sh.

**12:51** `pr aes_mac` was KILLED ~58 min in (measured ROI phase; runner log: "Terminated"), together with this
driver, by memory pressure, not by our guards: another user (dk33327) started ~10 GB of processes (cloud-code CLI +
VS Code servers) at ~12:46 while gem5 held ~19 GB; the host went into swap and systemd-oomd (active, 50 % memory-
pressure limit on user@1672313870.service, where the step17 tmux lived) emptied that cgroup. Our MemAvailable < 2 GB
guard never fired (swap kept MemAvailable above it). The incomplete point directory is left in place; the next driver
run moves it to attempts/ and reruns it. Lesson: the guards need a pressure (PSI) / swap check, and a restore should
not need 19 GB -> gem5 physical.cc patched (X86_MAC build only) to skip all-zero pages on checkpoint restore.

## 2026-12-01 12:53 — step19 tmux also gone; X86_MAC being rebuilt by the other session
- No tmux server; no gem5 running. scons build/X86_MAC -j4 restarted (pid 603585, other session). Step 17 driver NOT running and NOT auto-chained any more (the chain lived in tmux step19). Left alone pending the user / other session; restart with: tmux new-session -d -s step17 /home/pkk436/inmem_SecurityProject/step_17_section2_baselines/scripts/driver.sh
