# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Cruxia
"""The number stream. Every random-looking number in buto comes from here.

RECORD_SPEC.md section "Stream" is the rule; this file follows it.

    key      = SHA-256( domain || 0x00 || material )
    block(i) = SHA-256( "buto/stream/1" || 0x00 || key || uint64_be(i) )
    word(j)  = the big-endian 64-bit integer at bytes 8*(j mod 4) .. +8 of block(j div 4)

A word becomes a number in [-1, 1) as  (word >> 11) * 2**-52 - 1  (exact in binary64),
or an index below n as  word mod n.  Nothing here depends on numpy's random generator,
on the platform, or on the numpy version.
"""
from __future__ import annotations

import hashlib

import numpy as np

_TAG = b"buto/stream/1\x00"


def derive_key(domain: str, material: bytes) -> bytes:
    """A 32-byte stream key bound to one purpose (the domain) and one input (the material)."""
    return hashlib.sha256(domain.encode("ascii") + b"\x00" + material).digest()


def words(key: bytes, count: int) -> np.ndarray:
    """The first `count` words of the stream for `key`, as a uint64 array."""
    if len(key) != 32:
        raise ValueError("stream key must be 32 bytes")
    blocks = (count + 3) // 4
    prefix = _TAG + key
    buf = b"".join(hashlib.sha256(prefix + i.to_bytes(8, "big")).digest() for i in range(blocks))
    return np.frombuffer(buf, dtype=">u8", count=count).astype(np.uint64)


def signed(w: np.ndarray) -> np.ndarray:
    """Words to numbers in [-1, 1). Every step is exact in binary64."""
    return (w >> np.uint64(11)).astype(np.float64) * 2.0 ** -52 - 1.0


def below(w: np.ndarray, n: int) -> np.ndarray:
    """Words to indices in [0, n)."""
    return (w % np.uint64(n)).astype(np.int64)
