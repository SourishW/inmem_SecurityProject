# Step 18 — MAC one-time-pad fix (MODELING_PLAN.md, L1)

## The bug

A write carries `MAC_old ‖ MAC_new` (2 × 8 B) to the ECC chip. Both halves were
XORed with the **same** 8 B pad derived from the transaction counter `C_t`:

```
E_old = MAC_old ⊕ pad      E_new = MAC_new ⊕ pad
E_old ⊕ E_new = MAC_old ⊕ MAC_new          ← visible to anyone on the bus
```

The pad is used twice. A bus observer learns the XOR of every consecutive pair
of MACs for a line.

## The fix (proposed replacement text for report §4.2)

Derive keystream per **16 B metadata block** with domain separation, and never
split one 8 B pad across two fields:

```
P_j = AES_k( C_t[63:0] ‖ dir[7:0] ‖ j[7:0] ‖ rank[15:0] ‖ 0[31:0] )
      dir = 0x01 host→ECC chip (write), 0x02 ECC chip→host (read)
      j   = index of the 16 B block within this transaction's metadata

write:  E = (MAC_old ‖ MAC_new) ⊕ P_0          MAC_old ← P_0[0:8], MAC_new ← P_0[8:16]
read:   E = MAC ⊕ P_0[0:8]
```

- Each `(k, C_t, dir, j, rank)` tuple is used once, so every 8 B of keystream is
  used once.
- **Cost is unchanged.** Two 8 B MACs fill one AES-128 output, so a write still
  needs one AES call, as before. A second call (`j = 1`) is needed only when the
  metadata exceeds 16 B, e.g. 2 × 8 B MACs plus the §4.5 per-device CRC (32 b),
  or full 16 B MACs.
- `C_t` is known in advance, so both sides can precompute pads. What the ECC
  chip has to sustain is AES throughput (one block per write burst; two with
  CRC). That is a hardware-cost item for MODELING_PLAN.md L7, not a latency.
- What this does not change: the pad gives the metadata confidentiality, not
  integrity. Tampering with `E` still fails the compare-and-swap (wrong
  `MAC_old`) or the next read's MAC check (wrong `MAC_new`). That is the same
  detection path as before.
- It assumes both sides agree on `C_t` per transaction. Reordering by the
  untrusted CXL controller breaks that. See MODELING_PLAN.md **L4** (open).

## Effect on existing results

None. The gem5 model does no cryptography. The fixed scheme uses the same
number of AES operations per transaction, so Fig 4 and the Step 17 points stay
valid.

## Functional check

```sh
/usr/bin/python3 -I step_18_mac_pad_fix/scripts/check_mac_pad.py      # ~3 s, < 100 MB RAM
```

Result on 2026-12-01: **9/9 PASS**.
- The old scheme leaks `MAC_old ⊕ MAC_new` on 1000/1000 writes, so the bug is
  reproduced. The new scheme leaks on 0/1000.
- The pad inputs are unique, and every 8 B keystream chunk is unique, over
  2 M transactions (4 M chunks).
- AES blocks per transaction: write = 1, write + CRC = 2, read = 1.
- The protocol round trip works end to end: 3-phase initialization, then
  compare-and-swap accepts every honest write.
- Write redirection, a dropped write (`C_t` desync), and a replayed stale
  write are all rejected.
