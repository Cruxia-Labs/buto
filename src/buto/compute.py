# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Cruxia
"""The heavy arithmetic of an episode: training, test worlds, and error measures.

The writer and the checker both get their numbers here, and only here. Results are
kept by content, so the same question is never computed twice in one run.
"""
from __future__ import annotations

import os
import sys
from concurrent.futures import ProcessPoolExecutor

from . import experiments, model, npy, stream, task
from .receipt import sha256_ref


def _train_job(parent_bytes: bytes, experiment: str, h_pred: bytes) -> dict:
    """One training run. A plain function so that it can run in another process."""
    worlds_key = stream.derive_key("buto/train-worlds/1", h_pred)
    batches_key = stream.derive_key("buto/train-batches/1", h_pred)
    parent = npy.decode(parent_bytes, model.N_PARAMS)
    child, losses = experiments.train_child(parent, experiment, worlds_key, batches_key)
    if not (child[:model.N_FROZEN] == parent[:model.N_FROZEN]).all():
        raise RuntimeError("training changed the fixed part of the model")
    return {"worlds_key": worlds_key.hex(), "batches_key": batches_key.hex(),
            "child": npy.encode(child), "losses": npy.encode(losses),
            "loss_first": task.fmt(losses[0]), "loss_last": task.fmt(losses[-1])}


class Compute:
    def __init__(self, get_blob):
        self._get_blob = get_blob
        self._vectors, self._trained, self._worlds, self._measured = {}, {}, {}, {}

    def rebind(self, get_blob) -> None:
        """Read blobs from another copy of a record. Kept results stay valid: they are named by content."""
        self._get_blob = get_blob

    def vector(self, ref: str):
        """The model stored under a reference."""
        if ref not in self._vectors:
            self._vectors[ref] = npy.decode(self._get_blob(ref), model.N_PARAMS)
        return self._vectors[ref]

    def train(self, parent_ref: str, experiment: str, h_pred: bytes) -> dict:
        key = (parent_ref, experiment, h_pred)
        if key not in self._trained:
            self._trained[key] = _train_job(self._get_blob(parent_ref), experiment, h_pred)
        out = self._trained[key]
        self._vectors.setdefault(sha256_ref(out["child"]), npy.decode(out["child"], model.N_PARAMS))
        return out

    def warm(self, jobs: list) -> None:
        """Run several training jobs side by side. `jobs` holds (parent reference, experiment, h_pred)."""
        todo = [j for j in dict.fromkeys(jobs) if j not in self._trained]
        main_file = getattr(sys.modules.get("__main__"), "__file__", None)
        if len(todo) < 2 or not main_file or not os.path.exists(main_file):
            return      # worker processes need a main program they can load again
        try:
            with ProcessPoolExecutor(max_workers=min(len(todo), 4)) as pool:
                futures = [pool.submit(_train_job, self._get_blob(p), e, h) for p, e, h in todo]
                for job, fut in zip(todo, futures):
                    self._trained[job] = fut.result()
        except (OSError, RuntimeError):
            return      # no worker processes here; the jobs run one by one when they are needed

    def worlds(self, key: bytes) -> dict:
        """The test worlds for a key: the worlds, their correct answers, and their digest."""
        if key not in self._worlds:
            start, slots, values = task.make_worlds(key, experiments.TEST_WORLDS, experiments.TEST_HORIZON)
            self._worlds[key] = {"start": start, "slots": slots, "values": values,
                                 "answers": task.answers(start, slots, values),
                                 "digest": task.worlds_digest(start, slots, values)}
        return self._worlds[key]

    def measure(self, ref: str, key: bytes) -> dict:
        """The four error measures of one model on the test worlds for a key."""
        if (ref, key) not in self._measured:
            w = self.worlds(key)
            reports = model.rollout(self.vector(ref), w["start"], w["slots"], w["values"])
            self._measured[(ref, key)] = task.measures(reports, w["answers"], w["slots"])
        return self._measured[(ref, key)]
