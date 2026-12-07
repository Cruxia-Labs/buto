# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Cruxia
import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

EXAMPLE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "data", "example-record")


@pytest.fixture(scope="session")
def example_report():
    """The example record, checked once. Its kept results make the other checks fast."""
    from buto import store, verify
    report = verify.verify(store.Record.open(EXAMPLE))
    assert report.ok, report.problem
    return report


@pytest.fixture(autouse=True)
def _own_key_home(tmp_path, monkeypatch):
    """No test ever touches the real key folder."""
    monkeypatch.setenv("BUTO_HOME", str(tmp_path / "buto-home"))
