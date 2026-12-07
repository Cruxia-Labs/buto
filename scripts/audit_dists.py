#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Cruxia
"""Audit the built files before any upload. Exit 0 = publishable, 1 = not.

A package index keeps every uploaded version for ever, so the audit runs on the
exact files that would be uploaded, before the upload.

Checks:
  1. The sdist holds only files that git tracks, plus the build metadata.
  2. The wheel holds only the `buto` package and its metadata.
  3. No member name points at local tool state, a key, or an environment file.
  4. Tar headers carry no user or group names.
  5. The leak gate passes on every member of both files.
  6. The wheel is smaller than the size limit.

    python3 scripts/audit_dists.py [--deny-file PATH] [--max-wheel-kb 300]
"""
from __future__ import annotations

import argparse
import glob
import os
import re
import subprocess
import sys
import tarfile
import zipfile

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import scrub_gate  # noqa: E402

_BAD_NAME = re.compile(r"(^|/)(\.sagrada|\.env[^/]*|\.git|\.venv|operator_key[^/]*|[^/]*\.pem|[^/]*\.key)(/|$)")


def _fail(message: str) -> None:
    print(f"audit: NOT publishable: {message}", file=sys.stderr)
    raise SystemExit(1)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--deny-file")
    ap.add_argument("--max-wheel-kb", type=int, default=300)
    args = ap.parse_args(argv)
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    private = scrub_gate._load_private(args.deny_file, False)

    sdists = sorted(glob.glob(os.path.join(root, "dist", "buto-*.tar.gz")))
    wheels = sorted(glob.glob(os.path.join(root, "dist", "buto-*.whl")))
    if len(sdists) != 1 or len(wheels) != 1:
        _fail("dist/ must hold exactly one sdist and one wheel; build into an empty dist/")
    sdist, wheel = sdists[0], wheels[0]

    tracked = set(subprocess.run(["git", "-C", root, "ls-files"], capture_output=True,
                                 text=True, check=True).stdout.splitlines())
    findings = []
    with tarfile.open(sdist) as tar:
        members = tar.getmembers()
        prefix = members[0].name.split("/")[0] + "/"
        for m in members:
            rel = m.name[len(prefix):] if m.name.startswith(prefix) else m.name
            if m.isdir():
                continue
            if not m.isreg():
                _fail(f"sdist member is not a regular file: {rel}")
            if _BAD_NAME.search(rel):
                _fail(f"sdist member name is not allowed: {rel}")
            if rel not in tracked and rel != "PKG-INFO":
                _fail(f"sdist member is not tracked by git: {rel}")
            if m.uname or m.gname or m.uid or m.gid:
                _fail(f"sdist tar header carries a user or group: {rel}")
            body = tar.extractfile(m).read().decode("utf-8", "replace")
            findings += scrub_gate.scan_text(f"sdist:{rel}", body, private)

    with zipfile.ZipFile(wheel) as zf:
        for name in zf.namelist():
            if _BAD_NAME.search(name):
                _fail(f"wheel member name is not allowed: {name}")
            if not (name.startswith("buto/") or re.match(r"buto-[0-9][^/]*\.dist-info/", name)):
                _fail(f"wheel member is outside the package: {name}")
            body = zf.read(name).decode("utf-8", "replace")
            findings += scrub_gate.scan_text(f"wheel:{name}", body, private)

    if findings:
        for row in findings:
            print(row)
        _fail(f"{len(findings)} leak finding(s)")
    size_kb = os.path.getsize(wheel) / 1024
    if size_kb > args.max_wheel_kb:
        _fail(f"wheel is {size_kb:.0f} KB, over the {args.max_wheel_kb} KB limit")
    lists = "built-in + private list" if private else "built-in list only"
    print(f"audit: publishable. sdist {os.path.getsize(sdist) / 1024:.0f} KB, "
          f"wheel {size_kb:.0f} KB, closed member sets, clean headers, leak gate clean ({lists})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
