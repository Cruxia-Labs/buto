# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Cruxia
"""The second checker (JavaScript, written from RECORD_SPEC.md alone) agrees with the first."""
import hashlib
import json
import os
import random
import shutil
import subprocess

import pytest

import mutations
from buto import store, verify

CHECKER_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "src", "buto", "checker")
CHECKER = os.path.join(CHECKER_DIR, "buto_check.mjs")
NODE = shutil.which("node")
pytestmark = pytest.mark.skipif(not NODE or not os.path.exists(CHECKER), reason="needs Node and the second checker")


def second(path):
    res = subprocess.run([NODE, CHECKER, "--json", path], capture_output=True, text=True, timeout=300)
    doc = json.loads(res.stdout)
    assert res.returncode == (0 if doc["ok"] else 2 if doc["unreadable"] else 1)
    return doc


def test_the_carried_receipt_verifier_is_the_published_file():
    with open(os.path.join(CHECKER_DIR, "er1_verify.mjs"), "rb") as fh:
        digest = hashlib.sha256(fh.read()).hexdigest()
    notice = open(os.path.join(os.path.dirname(CHECKER_DIR), "..", "..", "NOTICE")).read()
    assert digest in notice


def test_example_record_passes_with_the_same_head(example_report):
    doc = second(mutations.EXAMPLE)
    assert doc["ok"] and doc["entries"] == example_report.entries and doc["head"] == example_report.head
    out = subprocess.run([NODE, CHECKER, mutations.EXAMPLE], capture_output=True, text=True).stdout
    assert "training was not run again by this checker; buto verify does that" in out
    assert out.strip().splitlines()[-1].startswith("PASS  buto-record/1 ")


@pytest.mark.parametrize("m", mutations.MUTATIONS, ids=lambda m: m.name)
def test_both_checkers_agree_on_every_known_mutation(m, tmp_path):
    dest = str(tmp_path / "rec")
    shutil.copytree(mutations.EXAMPLE, dest)
    m.apply(dest)
    doc = second(dest)
    if m.expect == "unreadable":
        assert doc["unreadable"]
    elif m.python_only:
        assert doc["ok"]              # only training again can catch this one; section 17 says so
    else:
        assert not doc["ok"] and not doc["unreadable"]
        if m.name != "the parent passed off as the child":
            assert doc["bad_entry"] == m.entry, doc["problem"]


def test_both_checkers_agree_on_random_forgeries(tmp_path, example_report):
    """Change one stated value at random, edit its rule to agree, sign everything again."""
    rng = random.Random(20261111)
    entries = mutations.load(mutations.EXAMPLE)
    for round_ in range(40):
        dest = str(tmp_path / f"r{round_}")
        shutil.copytree(mutations.EXAMPLE, dest)
        es = mutations.load(dest)
        i = rng.randrange(len(entries))
        names = sorted(es[i]["action"]["asserts"])
        name = rng.choice(names)
        old = es[i]["action"]["asserts"][name]
        new = rng.choice([old + "0", old[:-1] + ("x" if old[-1:] != "x" else "y"), "", "sha256:" + "7" * 64])
        mutations.state(es[i], name, new)
        mutations.resign(dest, es)
        try:
            first = verify.verify(store.Record.open(dest), compute=example_report.compute)
            mine = ("pass", None) if first.ok else ("fail", first.bad_entry)
        except store.RecordError:
            mine = ("unreadable", None)
        doc = second(dest)
        theirs = ("pass", None) if doc["ok"] else ("unreadable", None) if doc["unreadable"] else ("fail", doc["bad_entry"])
        assert mine == theirs, f"entry {i} {name}: {old!r} -> {new!r}: python {mine}, second {theirs} ({doc['problem']})"
        free = name.startswith("runtime.") or name in ("claim.by", "join.name", "mind.id")
        if not free:          # free names are recorded as given; every other value is recomputed
            assert mine[0] != "pass", f"entry {i} {name}: a forged value was accepted by both checkers"
