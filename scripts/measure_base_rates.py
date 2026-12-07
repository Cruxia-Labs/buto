#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Cruxia
"""How often does "the child's error will be lower" hold, for each admitted experiment?

Each run is one real episode from the public parent, written through the same gate as
`buto demo`, with a published key and a fixed clock. So every run is reproducible:
run this script again and you get the same table.

    python3 scripts/measure_base_rates.py [--runs 200] [--jobs 8] [--out BENCHMARKS.json]
"""
from __future__ import annotations

import argparse
import datetime
import json
import os
import shutil
import sys
import tempfile
import time
from concurrent.futures import ProcessPoolExecutor

try:
    import buto  # noqa: F401  (the installed package, if there is one)
except ImportError:
    sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "src"))


def one(job):
    experiment, index = job
    from buto import episode, keys, store

    class Mind:
        id = "measure/always-lower"

        def start(self, prompt, state):
            return json.dumps({"experiment": experiment, "direction": "lower",
                               "rationale": "A fixed rule for a measurement."}).encode("ascii")

    ticks = [datetime.datetime(2026, 1, 1, tzinfo=datetime.timezone.utc)]

    def clock():
        ticks[0] += datetime.timedelta(seconds=1)
        return ticks[0].strftime("%Y-%m-%dT%H:%M:%SZ")
    folder = tempfile.mkdtemp(prefix="buto-measure-")
    try:
        record = store.Record.create(os.path.join(folder, "r"), f"{index:032x}")
        session = episode.Session(record, keys.from_phrase("buto measurement key"), clock=clock)
        session.start(Mind())
        session.run()
        f = session.state.facts
        return {"experiment": experiment, "index": index,
                "child": f["e1.metric.child.post_edit_mse"], "parent": f["e1.metric.parent.post_edit_mse"],
                "direction": f["e1.result.direction"], "better_worlds": int(f["e1.result.worlds_child_better"])}
    finally:
        shutil.rmtree(folder, ignore_errors=True)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--runs", type=int, default=200, help="runs of 'repeat' (the others get a fifth of this)")
    ap.add_argument("--jobs", type=int, default=8)
    ap.add_argument("--out", default="BENCHMARKS.json")
    args = ap.parse_args()
    plan = [("repeat", args.runs), ("quick", args.runs), ("hot", args.runs // 5),
            ("gentle", args.runs // 5), ("longer", args.runs // 5)]
    jobs = [(name, i) for name, count in plan for i in range(1, count + 1)]
    started = time.time()
    with ProcessPoolExecutor(max_workers=args.jobs) as pool:
        rows = list(pool.map(one, jobs, chunksize=1))
    table = []
    for name, count in plan:
        mine = [r for r in rows if r["experiment"] == name]
        ratios = sorted(float(r["child"]) / float(r["parent"]) for r in mine)
        lower = sum(r["direction"] == "lower" for r in mine)
        table.append({"experiment": name, "runs": count, "child_lower": lower,
                      "ratio_min": round(ratios[0], 4), "ratio_median": round(ratios[len(ratios) // 2], 4),
                      "ratio_max": round(ratios[-1], 4)})
    with open(args.out, "w", encoding="ascii") as fh:
        json.dump({"table": table, "rows": rows}, fh, indent=1, sort_keys=True)
        fh.write("\n")
    print(f"| Experiment | Runs | Child lower | Share | Child/parent error: min | median | max |")
    print(f"|---|---|---|---|---|---|---|")
    for t in table:
        print(f"| `{t['experiment']}` | {t['runs']} | {t['child_lower']} | {100 * t['child_lower'] / t['runs']:.0f}% "
              f"| {t['ratio_min']} | {t['ratio_median']} | {t['ratio_max']} |")
    print(f"({len(rows)} episodes in {time.time() - started:.0f} s)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
