#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Cruxia
"""Make the fixed example record in tests/data/. Same bytes every time, on every machine.

The record uses every kind of entry, with two published keys and a fixed clock:

    episode 1 ('repeat') by the first key: a refused conclusion, an accepted one, a refused claim
    a second key joins and replicates episode 1 on its own worlds
    episode 2 ('hot') by the second key, an accepted claim, and a refused attempt to open episode 3

    python3 scripts/make_example.py            # writes tests/data/example-record and example-values.json
"""
from __future__ import annotations

import datetime
import json
import os
import shutil
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
try:
    import buto  # noqa: F401  (the installed package, if there is one)
except ImportError:
    sys.path.insert(0, os.path.join(ROOT, "src"))

from buto import episode, experiments, keys, minds, model, npy, store, stream, task  # noqa: E402

RECORD_ID = "00000000000000000000000000000001"
FIRST, SECOND = "buto example key: first", "buto example key: second"
FIXED_RUNTIME = {
    "runtime.numpy": "2.5.4",
    "runtime.platform": "Darwin-arm64",
    "runtime.python": "3.12.4",
}


class Clock:
    def __init__(self):
        self.t = datetime.datetime(2026, 1, 1, tzinfo=datetime.timezone.utc)

    def __call__(self) -> str:
        self.t += datetime.timedelta(seconds=1)
        return self.t.strftime("%Y-%m-%dT%H:%M:%SZ")


class Contradicting:
    """A mind that reports the opposite of the delivered result."""
    id = "example/contradicting"

    def conclude(self, prompt, state):
        ep = state.last()
        held = state.facts[f"e{ep.n}.result.prediction_held"]
        return json.dumps({"statement": "The prediction held, in my view.",
                           "direction_observed": state.facts[f"e{ep.n}.result.direction"],
                           "prediction_held": "no" if held == "yes" else "yes"}).encode("ascii")


class TypesDigits:
    """A mind that types a number instead of pointing at one."""
    id = "example/types-digits"

    def start(self, prompt, state):
        return json.dumps({"experiment": "gentle", "direction": "lower",
                           "rationale": "A rate of 0.0003 should help."}).encode("ascii")


def build(dest: str) -> store.Record:
    episode.runtime = lambda: dict(FIXED_RUNTIME)
    clock = Clock()
    record = store.Record.create(dest, RECORD_ID)
    scripted = minds.get("scripted")
    first = episode.Session(record, keys.from_phrase(FIRST), clock=clock)
    first.start(scripted)
    first.run()
    first.conclude(Contradicting())
    first.conclude(scripted)
    f = first.state.facts
    first.claim({"e1.metric.child.post_edit_mse": f["e1.metric.parent.post_edit_mse"]},
                "scripted/1 (a careless summary)")
    second = episode.Session(record, keys.from_phrase(SECOND), state=first.state,
                             compute=first.compute, clock=clock)
    second.join("second")
    second.replicate(1)
    second.start(scripted)
    second.run()
    second.conclude(scripted)
    second.claim({"e2.result.prediction_held": second.state.facts["e2.result.prediction_held"],
                  "e1.plan.test_worlds": "256"}, "a careful reader")
    second.start(TypesDigits())
    return record


def main() -> int:
    data = os.path.join(ROOT, "tests", "data")
    dest = os.path.join(data, "example-record")
    shutil.rmtree(dest, ignore_errors=True)
    os.makedirs(data, exist_ok=True)
    record = build(dest)
    key = stream.derive_key("buto/example/1", b"")
    start, slots, values = task.make_worlds(key, experiments.TEST_WORLDS, experiments.TEST_HORIZON)
    parent = npy.decode(experiments.public_parent_bytes(), model.N_PARAMS)
    m = task.measures(model.rollout(parent, start, slots, values), task.answers(start, slots, values), slots)
    values_doc = {
        "worlds": "worlds(SHA-256('buto/example/1' || 0x00), 256, 32)",
        "digest": task.worlds_digest(start, slots, values),
        "model": experiments.PUBLIC_PARENT,
        "measures": {name: task.fmt(v) for name, v in m["measures"].items()},
        "per_world_sum_first_3": [task.fmt(v) for v in m["per_world_post_sum"][:3]],
        "example_record_head": record.head(),
        "example_record_entries": len(record.entries),
    }
    with open(os.path.join(data, "example-values.json"), "w", encoding="ascii") as fh:
        json.dump(values_doc, fh, indent=1, sort_keys=True)
        fh.write("\n")
    print(f"example record: {len(record.entries)} entries, head {record.head()}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
