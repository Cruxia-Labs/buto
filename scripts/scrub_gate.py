#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Cruxia
"""Leak gate. Exit 0 = clean, 1 = leak found, 2 = the gate could not run.

Two lists are checked against every file.

1. The built-in list below. It holds shapes that never belong in a public
   repository: home-directory paths, private keys, access tokens, cloud
   account addresses, e-mail addresses, and lines that credit a tool as author.
2. A private list that is NOT stored in this repository. Give its path with
   `--deny-file` or the `BUTO_DENY_FILE` environment variable. It holds one
   regular expression per line; lines that start with `#` are comments.

A match from the private list is reported by file, line and rule number only.
The matched text is never printed, so a log of this gate cannot leak the list.

    python3 scripts/scrub_gate.py                      # built-in list, tracked files
    python3 scripts/scrub_gate.py --require-deny-file  # fail if the private list is absent
    python3 scripts/scrub_gate.py --history            # every blob in git history
    python3 scripts/scrub_gate.py --path dist/unpacked # any folder, e.g. an unpacked wheel
"""
from __future__ import annotations

import argparse
import os
import re
import subprocess
import sys

# The patterns are assembled from fragments so that this file passes its own gate.
_BUILTIN = [
    ("home-path", "/" + "Users/" + r"[A-Za-z0-9._-]+"),
    ("home-path", "/" + "home/" + r"[a-z][a-z0-9._-]*/"),
    ("private-key", "-----BEGIN [A-Z ]*PRIVATE " + "KEY-----"),
    ("token", r"\bsk-" + r"ant-[A-Za-z0-9_-]{16,}"),
    ("token", r"\bsk-" + r"[A-Za-z0-9]{32,}"),
    ("token", r"\bAK" + r"IA[0-9A-Z]{16}\b"),
    ("token", r"\bgh" + r"[pousr]_[A-Za-z0-9]{30,}"),
    ("token", r"\bpypi-" + r"[A-Za-z0-9_-]{40,}"),
    ("cloud-address", r"\b[0-9]{12}\." + r"dkr\.ecr\."),
    ("cloud-address", r"amazon" + r"aws\.com"),
    ("email", r"[A-Za-z0-9._%+-]+@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)*\.[A-Za-z]{2,}"),
    ("tool-credit", "Co-" + "Authored-" + "By"),
    ("tool-credit", "Generated " + "with"),
    ("tool-credit", "\U0001F916"),
]
_BUILTIN_RX = [(label, re.compile(rx, re.IGNORECASE if label == "tool-credit" else 0))
               for label, rx in _BUILTIN]
# Addresses that are allowed to appear (documentation domains, package index hosts).
_EMAIL_ALLOW = re.compile(r"@(example\.(com|org|net)|users\.noreply\.github\.com)$", re.I)
_SKIP_DIRS = {".git", ".venv", "dist", "build", "__pycache__", ".pytest_cache", "node_modules"}


def _load_private(path: str | None, required: bool) -> list:
    path = path or os.environ.get("BUTO_DENY_FILE")
    if not path or not os.path.isfile(path):
        if required:
            print("scrub gate: the private list is required but was not found", file=sys.stderr)
            raise SystemExit(2)
        return []
    out = []
    with open(path, encoding="utf-8") as fh:
        for raw in fh:
            line = raw.strip()
            if line and not line.startswith("#"):
                out.append(re.compile(line, re.IGNORECASE))
    return out


def _tracked_files(root: str) -> list:
    try:
        res = subprocess.run(["git", "-C", root, "ls-files", "-co", "--exclude-standard"],
                             capture_output=True, text=True, check=True)
        return [os.path.join(root, p) for p in res.stdout.splitlines() if p]
    except (OSError, subprocess.CalledProcessError):
        return _walk(root)


def _walk(root: str) -> list:
    out = []
    for dirpath, dnames, fnames in os.walk(root):
        dnames[:] = sorted(d for d in dnames if d not in _SKIP_DIRS)
        out.extend(os.path.join(dirpath, fn) for fn in sorted(fnames))
    return out


def scan_text(label: str, text: str, private: list) -> list:
    """Return a list of findings for one document."""
    found = []
    for number, line in enumerate(text.splitlines(), 1):
        for kind, rx in _BUILTIN_RX:
            for m in rx.finditer(line):
                if kind == "email" and _EMAIL_ALLOW.search(m.group(0)):
                    continue
                found.append(f"{label}:{number}: [{kind}]")
        for index, rx in enumerate(private, 1):
            if rx.search(line):
                found.append(f"{label}:{number}: [private rule {index}]")
    return found


def _scan_history(root: str, private: list) -> list:
    """Scan every blob reachable from any ref. A deleted file is still published."""
    res = subprocess.run(["git", "-C", root, "rev-list", "--all", "--objects"],
                         capture_output=True, text=True, check=True)
    found, seen = [], set()
    for row in res.stdout.splitlines():
        sha, _, name = row.partition(" ")
        if not name or sha in seen:
            continue
        seen.add(sha)
        kind = subprocess.run(["git", "-C", root, "cat-file", "-t", sha],
                              capture_output=True, text=True).stdout.strip()
        if kind != "blob":
            continue
        data = subprocess.run(["git", "-C", root, "cat-file", "blob", sha],
                              capture_output=True).stdout
        found += scan_text(f"history:{name}@{sha[:8]}", data.decode("utf-8", "replace"), private)
    for row in subprocess.run(["git", "-C", root, "log", "--all", "--format=%H%x00%an <%ae>%x00%B%x01"],
                              capture_output=True, text=True).stdout.split("\x01"):
        if not row.strip():
            continue
        sha, _, rest = row.strip().partition("\x00")
        _author, _, message = rest.partition("\x00")
        found += [f.replace("[email]", "[email in message]")
                  for f in scan_text(f"commit:{sha[:8]}", message, private)]
    return found


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Refuse private names, secrets and tool credits.")
    ap.add_argument("--deny-file")
    ap.add_argument("--require-deny-file", action="store_true")
    ap.add_argument("--history", action="store_true", help="scan every blob in git history")
    ap.add_argument("--path", help="scan this folder instead of the repository's files")
    args = ap.parse_args(argv)

    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    private = _load_private(args.deny_file, args.require_deny_file)
    findings, count = [], 0
    if args.history:
        findings = _scan_history(root, private)
    else:
        base = os.path.abspath(args.path) if args.path else root
        files = _walk(base) if args.path else _tracked_files(root)
        for path in files:
            try:
                with open(path, "rb") as fh:
                    data = fh.read()
            except OSError:
                continue
            count += 1
            findings += scan_text(os.path.relpath(path, base), data.decode("utf-8", "replace"), private)
    where = "history" if args.history else f"{count} files"
    lists = "built-in + private list" if private else "built-in list only"
    if findings:
        for row in findings:
            print(row)
        print(f"scrub gate: {len(findings)} finding(s) in {where} ({lists})", file=sys.stderr)
        return 1
    print(f"scrub gate: clean ({where}, {lists})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
