| kernel | variant | IPC | overhead vs B0 | data |
|---|---|---|---|---|
| bc | Unprotected (B0) | 0.198997 | — | step21 rerun |
| bc | C (B1) | 0.162387 | 22.55 % | step21 rerun |
| bc | C+I, MAC in ECC, +10 ns verify (B3) | 0.155144 | 28.27 % | step21 rerun |
| bc | C+I, separate MAC request (B2) | 0.157928 | 26.01 % | step21 rerun |
| bc | InMem (perf. = SecDDR/B7 at 1 core) | 0.162251 | 22.65 % | step21 rerun |
| bc | InMem(Resize) | 0.149217 | 33.36 % | step21 rerun |
| bc | InMem(Resize), cost model | 0.145782 | 36.50 % | step21 rerun |
| bc | InMem, 256 KiB MAC_old store, cost model | 0.158379 | 25.65 % | step21 rerun |
| bc | SGX MEE tree (B4, simulated, no MAC check) | 0.142252 | 39.89 % | step21 rerun |
| bc | SGX MEE tree (B4, simulated) + 10 ns check on all reads | 0.136604 | 45.67 % | step21 rerun |
| bc | Morphable-shaped tree (B6, simulated, no MAC check, no overflow) | 0.162175 | 22.71 % | step21 rerun |
| bc | Morphable-shaped tree (B6, simulated) + 10 ns check on all reads | 0.154624 | 28.70 % | step21 rerun |
| pr | Unprotected (B0) | 0.377431 | — | step21 rerun |
| pr | C (B1) | 0.307482 | 22.75 % | step21 rerun |
| pr | C+I, MAC in ECC, +10 ns verify (B3) | 0.294111 | 28.33 % | step21 rerun |
| pr | C+I, separate MAC request (B2) | 0.300587 | 25.56 % | step21 rerun |
| pr | InMem (perf. = SecDDR/B7 at 1 core) | 0.307468 | 22.75 % | step21 rerun |
| pr | InMem(Resize) | 0.295803 | 27.60 % | step21 rerun |
| pr | InMem(Resize), cost model | 0.288449 | 30.85 % | step21 rerun |
| pr | InMem, 256 KiB MAC_old store, cost model | 0.300074 | 25.78 % | step21 rerun |
| pr | SGX MEE tree (B4, simulated, no MAC check) | 0.297155 | 27.02 % | step21 rerun |
| pr | SGX MEE tree (B4, simulated) + 10 ns check on all reads | 0.284740 | 32.55 % | step21 rerun |
| pr | Morphable-shaped tree (B6, simulated, no MAC check, no overflow) | 0.307168 | 22.87 % | step21 rerun |
| pr | Morphable-shaped tree (B6, simulated) + 10 ns check on all reads | 0.293880 | 28.43 % | step21 rerun |
| pr_spmv | Unprotected (B0) | 0.277312 | — | step21 rerun |
| pr_spmv | C (B1) | 0.222263 | 24.77 % | step21 rerun |
| pr_spmv | C+I, MAC in ECC, +10 ns verify (B3) | 0.210395 | 31.81 % | step21 rerun |
| pr_spmv | C+I, separate MAC request (B2) | 0.216866 | 27.87 % | step21 rerun |
| pr_spmv | InMem (perf. = SecDDR/B7 at 1 core) | 0.222264 | 24.77 % | step21 rerun |
| pr_spmv | InMem(Resize) | 0.218110 | 27.14 % | step21 rerun |
| pr_spmv | InMem(Resize), cost model | 0.211051 | 31.40 % | step21 rerun |
| pr_spmv | InMem, 256 KiB MAC_old store, cost model | 0.214822 | 29.09 % | step21 rerun |
| pr_spmv | SGX MEE tree (B4, simulated, no MAC check) | 0.214059 | 29.55 % | step21 rerun |
| pr_spmv | SGX MEE tree (B4, simulated) + 10 ns check on all reads | 0.204272 | 35.76 % | step21 rerun |
| pr_spmv | Morphable-shaped tree (B6, simulated, no MAC check, no overflow) | 0.222100 | 24.86 % | step21 rerun |
| pr_spmv | Morphable-shaped tree (B6, simulated) + 10 ns check on all reads | 0.210203 | 31.93 % | step21 rerun |
