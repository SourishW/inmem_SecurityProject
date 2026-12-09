| configuration | kernel | old model (%) | new model (%) | difference (pp) | C (%) |
|---|---|---|---|---|---|
| MAC_old in LLC | bc | 33.36 | 36.50 | +3.14 | 22.54 |
| MAC_old in LLC | pr | 27.60 | 30.85 | +3.25 | 22.75 |
| MAC_old in LLC | pr_spmv | 27.14 | 31.40 | +4.25 | 24.77 |
| MAC_old in LLC | stream | 26.94 | 27.12 | +0.18 | 27.93 |
| Dedicated MAC_old store | bc | 22.65 | 25.65 | +3.00 | 22.54 |
| Dedicated MAC_old store | pr | 22.75 | 25.78 | +3.02 | 22.75 |
| Dedicated MAC_old store | pr_spmv | 24.77 | 29.09 | +4.32 | 24.77 |
| Dedicated MAC_old store | stream | 27.92 | 29.47 | +1.55 | 27.93 |

| mechanism | BC | PR | PR-SPMV | STREAM | Old model |
|---|---|---|---|---|---|
| Crypto latency per CXL read (ns): host AES + blocking MAC verify + engine queueing | 50.0 | 50.0 | 50.0 | 50.0 | 40 (AES only, at the device) |
| Crypto latency per CXL write (ns): encrypt + MAC_new before the write leaves the host | 40.0 | 40.0 | 40.0 | 40.0 | 40 |
| of which queueing behind other blocks on the AES / MAC engines (ns per op) | 0.0 | 0.0 | 0.0 | 0.0 | 0 (no engine) |
| CXL write bursts done as ECC-chip compare-and-swap (DDR5 RMW, tCCD_L_WR 20 ns) | 100.0 % | 100.0 % | 100.0 % | 100.0 % | 0 % (plain write) |
| ECC-chip one-time-pad AES stall per burst (ns) | 0.0 | 0.0 | 0.0 | 0.0 | 0 (pads free) |
| MAC_old fetches per 1k instructions (256 KiB store only) | 0.0 | 0.0 | 0.0 | 1.1 | 0 (never misses) |
