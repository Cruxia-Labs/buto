# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Cruxia
"""Signing keys. They live outside every record folder and are never written into one.

A key is 32 random bytes in `~/.buto/keys/<name>.key` (or under `$BUTO_HOME`). A
record holds public keys only. A key made here proves that the same key signed a
run of entries. It does not prove who held it.
"""
from __future__ import annotations

import hashlib
import os
import re

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

_NAME = re.compile(r"^[a-z0-9][a-z0-9_-]{0,31}\Z")


def home() -> str:
    return os.environ.get("BUTO_HOME") or os.path.join(os.path.expanduser("~"), ".buto")


def load_or_create(name: str) -> Ed25519PrivateKey:
    """The key called `name`. It is created on first use."""
    if not _NAME.match(name):
        raise ValueError("a key name is 1 to 32 characters: a-z, 0-9, '-' or '_'")
    folder = os.path.join(home(), "keys")
    path = os.path.join(folder, name + ".key")
    if not os.path.exists(path):
        os.makedirs(folder, mode=0o700, exist_ok=True)
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "w") as fh:
            fh.write(os.urandom(32).hex() + "\n")
    with open(path, encoding="ascii") as fh:
        seed = bytes.fromhex(fh.read().strip())
    if len(seed) != 32:
        raise ValueError(f"the key file for '{name}' is damaged")
    return Ed25519PrivateKey.from_private_bytes(seed)


def from_phrase(phrase: str) -> Ed25519PrivateKey:
    """A key anyone can rebuild from a public phrase. For published examples and tests only."""
    return Ed25519PrivateKey.from_private_bytes(hashlib.sha256(phrase.encode("utf-8")).digest())
