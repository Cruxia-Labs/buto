#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Cruxia
"""Pack a record zip as a shipped specimen: the same zip without the public parent.

The package already carries the public parent, and `buto reopen` puts it back into the
folder (the bytes are pinned by hash). Leaving it out keeps the package small.

    python3 scripts/pack_specimen.py made-on-linux.zip src/buto/assets/specimen-linux-x86_64.zip
"""
import sys
import zipfile

try:
    import buto  # noqa: F401
except ImportError:
    import os
    sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "src"))
from buto import experiments  # noqa: E402

source, dest = sys.argv[1], sys.argv[2]
skip = "blobs/sha256/" + experiments.PUBLIC_PARENT[7:]
with zipfile.ZipFile(source) as zin, zipfile.ZipFile(dest, "w", zipfile.ZIP_DEFLATED) as zout:
    for info in sorted(zin.infolist(), key=lambda i: i.filename):
        if info.filename == skip:
            continue
        out = zipfile.ZipInfo(info.filename, date_time=(1980, 1, 1, 0, 0, 0))
        out.compress_type = zipfile.ZIP_DEFLATED
        out.external_attr = 0o644 << 16
        out.create_system = 3
        zout.writestr(out, zin.read(info))
print(f"{dest}: packed without the public parent")
