# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Cruxia
"""Every way we know to damage or forge the example record is caught, at the right entry."""
import shutil

import pytest

import mutations
from buto import store, verify


def test_there_are_at_least_sixty():
    assert len(mutations.MUTATIONS) >= 60
    assert len({m.name for m in mutations.MUTATIONS}) == len(mutations.MUTATIONS)


@pytest.mark.parametrize("m", mutations.MUTATIONS, ids=lambda m: m.name)
def test_mutation_is_caught(m, tmp_path, example_report):
    dest = str(tmp_path / "rec")
    shutil.copytree(mutations.EXAMPLE, dest)
    m.apply(dest)
    try:
        report = verify.verify(store.Record.open(dest), compute=example_report.compute)
    except store.RecordError:
        assert m.expect == "unreadable"
        return
    assert m.expect == "fail"
    assert not report.ok
    assert report.bad_entry == m.entry, report.problem


def test_a_cut_off_tail_is_a_valid_shorter_record(tmp_path, example_report):
    """Cutting entries off the end leaves a valid chain. Only a published head can show it."""
    import os
    dest = str(tmp_path / "rec")
    shutil.copytree(mutations.EXAMPLE, dest)
    for i in (21, 20, 19):
        os.remove(os.path.join(dest, "receipts", f"{i:06d}.json"))
    short = store.Record.open(dest)
    report = verify.verify(short, compute=example_report.compute)
    assert report.ok and report.entries == 19
    full_head = example_report.head
    assert verify.position_of(short, full_head) is None           # the published head is not in the cut record
    assert verify.position_of(store.Record.open(mutations.EXAMPLE), short.head()) == 18
