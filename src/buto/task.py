# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Cruxia
"""The task: worlds, edits, the correct answer, and the four error measures.

A world is 8 slots, each holding 2 numbers (16 numbers in all). An edit names one
slot and gives it 2 new numbers. The correct answer after an edit is the plain
overwrite. A model sees the starting world and the edits one by one, and must report
all 16 numbers after each edit.

RECORD_SPEC.md sections "Worlds" and "Measures" are the rule; this file follows them.
"""
from __future__ import annotations

import hashlib

import numpy as np

from . import stream

SLOTS, WIDTH, OBS = 8, 2, 16
MEASURES = ("addressed_mse", "overall_mse", "post_edit_mse", "unrelated_mse")


def make_worlds(key: bytes, count: int, horizon: int):
    """`count` worlds with `horizon` edits each, from one stream.

    Per world the stream gives 16 numbers (the start), then for each edit one slot
    index and 2 numbers. Returns (start, slots, values) with shapes
    (count, 16), (count, horizon), (count, horizon, 2).
    """
    per = OBS + 3 * horizon
    w = stream.words(key, count * per).reshape(count, per)
    start = stream.signed(w[:, :OBS])
    edits = w[:, OBS:].reshape(count, horizon, 3)
    slots = stream.below(edits[:, :, 0], SLOTS)
    values = stream.signed(edits[:, :, 1:])
    return start, slots, values


def answers(start: np.ndarray, slots: np.ndarray, values: np.ndarray) -> np.ndarray:
    """The correct world after 0, 1, ..., horizon edits. Shape (count, horizon + 1, 16)."""
    count, horizon = slots.shape
    out = np.empty((count, horizon + 1, OBS))
    out[:, 0] = start
    rows = np.arange(count)
    for t in range(horizon):
        cur = out[:, t].copy()
        cur[rows, 2 * slots[:, t]] = values[:, t, 0]
        cur[rows, 2 * slots[:, t] + 1] = values[:, t, 1]
        out[:, t + 1] = cur
    return out


def worlds_digest(start: np.ndarray, slots: np.ndarray, values: np.ndarray) -> str:
    """One hash that names a set of worlds exactly."""
    count, horizon = slots.shape
    h = hashlib.sha256()
    h.update(b"buto/worlds/1\x00" + count.to_bytes(4, "big") + horizon.to_bytes(4, "big"))
    h.update(np.ascontiguousarray(start, dtype="<f8").tobytes())
    h.update(np.ascontiguousarray(slots, dtype=np.uint8).tobytes())
    h.update(np.ascontiguousarray(values, dtype="<f8").tobytes())
    return "sha256:" + h.hexdigest()


def seq_sum(values) -> float:
    """Add in order, left to right. Not Python's sum(), which compensates since 3.12."""
    total = 0.0
    for v in values:
        total += v
    return total


def measures(reports: np.ndarray, correct: np.ndarray, slots: np.ndarray) -> dict:
    """The four error measures, and the per-world sums used for the paired count.

    `reports` and `correct` have shape (count, horizon + 1, 16). Squared errors are
    added in index order (world, step, number). Every measure is a plain float.
    """
    count, steps, _ = reports.shape
    horizon = steps - 1
    sq = (reports - correct) * (reports - correct)
    post = sq[:, 1:]
    hit = np.zeros((count, horizon, OBS), dtype=bool)
    rows = np.arange(count)[:, None]
    cols = np.arange(horizon)[None, :]
    hit[rows, cols, 2 * slots] = True
    hit[rows, cols, 2 * slots + 1] = True
    n_post = count * horizon * OBS
    out = {
        "addressed_mse": seq_sum(post[hit].tolist()) / (count * horizon * WIDTH),
        "overall_mse": seq_sum(sq.reshape(-1).tolist()) / (count * steps * OBS),
        "post_edit_mse": seq_sum(post.reshape(-1).tolist()) / n_post,
        "unrelated_mse": seq_sum(post[~hit].tolist()) / (count * horizon * (OBS - WIDTH)),
    }
    per_world = [seq_sum(row) for row in post.reshape(count, -1).tolist()]
    return {"measures": out, "per_world_post_sum": per_world}


def fmt(x: float) -> str:
    """A float as the shortest decimal string that reads back to the same float."""
    if x != x or x in (float("inf"), float("-inf")):
        raise ValueError("a measure is not a finite number")
    return repr(float(x))
