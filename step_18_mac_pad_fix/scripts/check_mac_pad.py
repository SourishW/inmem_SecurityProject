#!/usr/bin/env python3
"""Functional check of InMem's metadata one-time pad (MODELING_PLAN.md, L1).

Reference model only: no timing, no gem5. It models the host and the ECC-chip
logic of one rank sharing a key and a transaction counter C_t, and the 16 B
metadata block a write carries (MAC_old || MAC_new, 8 B each) or a read returns
(MAC, 8 B).

  old scheme  pad8 = AES_k(C_t)[0:8], XORed into BOTH 8 B MACs (the bug)
  new scheme  P_j  = AES_k(C_t || dir || j || rank), one 16 B block per 16 B of
              metadata; MAC_old uses P_0[0:8], MAC_new uses P_0[8:16]

Run:  /usr/bin/python3 -I check_mac_pad.py [--n 1000000]
Exit status 0 = every check passed.
"""

import argparse
import os
import struct
import sys

from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes

DIR_WRITE = 0x01  # host -> ECC chip
DIR_READ = 0x02   # ECC chip -> host
BLOCK = 16


class Prf:
    """AES-128 used as a PRF on 16 B blocks (batched for speed)."""

    def __init__(self, key: bytes):
        self._enc = Cipher(algorithms.AES(key), modes.ECB()).encryptor()
        self.calls = 0

    def blocks(self, inputs: bytes) -> bytes:
        assert len(inputs) % BLOCK == 0
        self.calls += len(inputs) // BLOCK
        return self._enc.update(inputs)


def pad_input(ct: int, direction: int, blk: int, rank: int) -> bytes:
    # 64b C_t | 8b dir | 8b block index | 16b rank id | 32b zero
    return struct.pack(">QBBHI", ct, direction, blk, rank, 0)


def xor(a: bytes, b: bytes) -> bytes:
    return bytes(x ^ y for x, y in zip(a, b))


# ---------------------------------------------------------------- schemes ---

def old_write_pads(prf: Prf, ct: int):
    p = prf.blocks(struct.pack(">Q", ct) + bytes(8))[:8]
    return p, p  # same 8 B pad for MAC_old and MAC_new


def new_meta_pad(prf: Prf, ct: int, direction: int, nbytes: int, rank=0):
    nblk = (nbytes + BLOCK - 1) // BLOCK
    inp = b"".join(pad_input(ct, direction, j, rank) for j in range(nblk))
    return prf.blocks(inp)[:nbytes]


class EccChip:
    """ECC-chip side: stored MAC per line, own copy of C_t, compare-and-swap."""

    def __init__(self, key: bytes, rank=0):
        self.prf = Prf(key)
        self.ct = 0
        self.rank = rank
        self.stored = {}

    def write(self, line: int, enc_meta: bytes) -> bool:
        pad = new_meta_pad(self.prf, self.ct, DIR_WRITE, 16, self.rank)
        self.ct += 1
        meta = xor(enc_meta, pad)
        mac_old, mac_new = meta[:8], meta[8:]
        if self.stored.get(line) != mac_old:
            return False  # reject: wrong location, replay, or desync
        self.stored[line] = mac_new
        return True

    def read(self, line: int) -> bytes:
        pad = new_meta_pad(self.prf, self.ct, DIR_READ, 8, self.rank)
        self.ct += 1
        return xor(self.stored[line], pad)


class Host:
    def __init__(self, key: bytes, rank=0):
        self.prf = Prf(key)
        self.ct = 0
        self.rank = rank

    def enc_write(self, mac_old: bytes, mac_new: bytes) -> bytes:
        pad = new_meta_pad(self.prf, self.ct, DIR_WRITE, 16, self.rank)
        self.ct += 1
        return xor(mac_old + mac_new, pad)

    def dec_read(self, enc_mac: bytes) -> bytes:
        pad = new_meta_pad(self.prf, self.ct, DIR_READ, 8, self.rank)
        self.ct += 1
        return xor(enc_mac, pad)


# ----------------------------------------------------------------- checks ---

RESULTS = []


def check(name: str, ok: bool, detail: str = ""):
    RESULTS.append(ok)
    print(f"[{'PASS' if ok else 'FAIL'}] {name}" + (f"  ({detail})" if detail else ""))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--n", type=int, default=1_000_000,
                    help="transactions for the pad-uniqueness check")
    args = ap.parse_args()
    key = os.urandom(16)

    # 1. The old scheme leaks MAC_old xor MAC_new (demonstrates the bug).
    prf = Prf(key)
    leaks = 0
    for ct in range(1000):
        mo, mn = os.urandom(8), os.urandom(8)
        po, pn = old_write_pads(prf, ct)
        if xor(xor(mo, po), xor(mn, pn)) == xor(mo, mn):
            leaks += 1
    check("old scheme: bus observer recovers MAC_old^MAC_new", leaks == 1000,
          f"{leaks}/1000 writes leak -> bug reproduced")

    # 2. New scheme: the same observation reveals nothing.
    prf = Prf(key)
    leaks = 0
    for ct in range(1000):
        mo, mn = os.urandom(8), os.urandom(8)
        e = xor(mo + mn, new_meta_pad(prf, ct, DIR_WRITE, 16))
        if xor(e[:8], e[8:]) == xor(mo, mn):
            leaks += 1
    check("new scheme: E_hi^E_lo no longer equals MAC_old^MAC_new", leaks == 0,
          f"{leaks}/1000")

    # 3. Pad inputs never repeat; no 8 B keystream chunk is used twice
    #    (across halves, directions, or transactions).
    prf = Prf(key)
    inputs = b"".join(pad_input(ct, d, 0, 0)
                      for ct in range(args.n) for d in (DIR_WRITE, DIR_READ))
    n_in = len(inputs) // BLOCK
    distinct_in = len({inputs[i:i + BLOCK] for i in range(0, len(inputs), BLOCK)})
    check("pad inputs (C_t, dir, blk, rank) unique", distinct_in == n_in,
          f"{n_in:,} inputs")
    ks = prf.blocks(inputs)
    chunks = {ks[i:i + 8] for i in range(0, len(ks), 8)}
    # 2*n_in 64-bit chunks; a random collision has prob ~ (2n)^2 / 2^65 (< 1e-6)
    check("8 B keystream chunks unique", len(chunks) == 2 * n_in,
          f"{2 * n_in:,} chunks")

    # 4. AES calls per transaction: 2x8 B MACs fit one block; +4 B CRC needs 2.
    prf = Prf(key)
    new_meta_pad(prf, 0, DIR_WRITE, 16)
    one = prf.calls
    new_meta_pad(prf, 1, DIR_WRITE, 16 + 4)
    two = prf.calls - one
    rd0 = prf.calls
    new_meta_pad(prf, 2, DIR_READ, 8)
    rd = prf.calls - rd0
    check("AES blocks: write 2x8B=1, write 2x8B+CRC=2, read 8B=1",
          (one, two, rd) == (1, 2, 1), f"{one}, {two}, {rd}")

    # 5. End-to-end compare-and-swap with matched counters.
    host, chip = Host(key), EccChip(key)
    host_macs = {}
    for line in range(64):  # initialization: chip holds arbitrary values
        chip.stored[line] = os.urandom(8)
    ok = True
    for line in range(64):  # phase 1: read initial values
        host_macs[line] = host.dec_read(chip.read(line))
        ok &= host_macs[line] == chip.stored[line]
    for line in range(64):  # phase 2: write real MACs
        new = os.urandom(8)
        ok &= chip.write(line, host.enc_write(host_macs[line], new))
        host_macs[line] = new
    for line in range(64):  # phase 3: confirm
        ok &= host.dec_read(chip.read(line)) == host_macs[line]
    check("round trip: init read/write/read + CAS accepts honest writes", ok)

    # 6. Write redirected to another line -> MAC_old mismatch -> rejected.
    new = os.urandom(8)
    accepted = chip.write(7, host.enc_write(host_macs[3], new))  # meant for 3
    check("write redirection rejected", not accepted)
    host_macs_redirect_ok = not accepted
    # resync: both sides consumed one C_t, chip state unchanged
    # 7. Dropped transaction -> counters desync -> next write rejected.
    host.enc_write(host_macs[5], os.urandom(8))  # dropped on the bus
    new = os.urandom(8)
    accepted = chip.write(5, host.enc_write(host_macs[5], new))
    check("dropped write -> C_t desync -> next write rejected",
          not accepted and host_macs_redirect_ok)

    # 8. Replay of an earlier valid encrypted write -> wrong C_t -> rejected.
    h2, c2 = Host(key), EccChip(key)
    c2.stored[0] = b"\x00" * 8
    m1 = os.urandom(8)
    w1 = h2.enc_write(b"\x00" * 8, m1)
    c2.write(0, w1)
    stale = w1
    h2.enc_write(m1, os.urandom(8))  # host moves on (this write is suppressed)
    check("replayed stale write rejected", not c2.write(0, stale))

    passed = sum(RESULTS)
    print(f"\n{passed}/{len(RESULTS)} checks passed")
    return 0 if passed == len(RESULTS) else 1


if __name__ == "__main__":
    sys.exit(main())
