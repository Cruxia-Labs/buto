# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Cruxia
"""One way to write a vector of 64-bit floats as bytes.

The bytes are a valid NumPy `.npy` file (version 1.0, little-endian float64, one
dimension), so `numpy.load` reads them. But buto never calls `numpy.save` or
`numpy.load`: the header is fixed by the length, so the bytes are the same on every
machine and with every NumPy version, and the reader accepts nothing else.

RECORD_SPEC.md section "Vectors" is the rule; this file follows it.
"""
from __future__ import annotations

import numpy as np

_MAGIC = b"\x93NUMPY\x01\x00"


def _header(length: int) -> bytes:
    text = "{'descr': '<f8', 'fortran_order': False, 'shape': (%d,), }" % length
    pad = -(len(_MAGIC) + 2 + len(text) + 1) % 64
    body = (text + " " * pad + "\n").encode("ascii")
    return _MAGIC + len(body).to_bytes(2, "little") + body


def encode(vec: np.ndarray) -> bytes:
    vec = np.asarray(vec)
    if vec.ndim != 1 or vec.dtype != np.float64:
        raise ValueError("only a one-dimensional float64 vector can be stored")
    if not np.isfinite(vec).all():
        raise ValueError("a stored vector must hold finite numbers only")
    return _header(vec.shape[0]) + vec.astype("<f8").tobytes()


def decode(data: bytes, length: int) -> np.ndarray:
    """Read a vector of exactly `length` numbers. Any other shape of bytes is refused."""
    head = _header(length)
    if len(data) != len(head) + 8 * length or data[:len(head)] != head:
        raise ValueError(f"not a stored vector of {length} numbers")
    vec = np.frombuffer(data, dtype="<f8", offset=len(head)).astype(np.float64)
    if not np.isfinite(vec).all():
        raise ValueError("a stored vector holds a number that is not finite")
    return vec
