# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Cruxia
"""The admitted experiments, and the public parent model.

An episode may run only an experiment from this list. The investigator chooses one
and predicts its effect; it cannot invent settings. Every experiment starts from a
parent model, trains a child, and asks one question: on fresh worlds with 32 edits
each, is the child's error lower than the unchanged parent's?

The first parent is public. Anyone can rebuild it from nothing with
`build_public_parent()` and get the same bytes; both checkers pin its hash.

RECORD_SPEC.md sections "Experiments" and "Public parent" are the rule.
"""
from __future__ import annotations

from importlib import resources

import numpy as np

from . import model, npy, stream
from .receipt import sha256_ref

METRIC = "post_edit_mse"
TEST_WORLDS, TEST_HORIZON = 256, 32
TRAIN_WORLDS, TRAIN_BATCH = 4096, 64

# name -> (what is done to the parent, training steps, learning rate as written, edits per training world)
EXPERIMENTS = {
    "repeat": ("Train 4,096 more steps with the same settings.", 4096, "0.001", 2),
    "hot": ("Train 4,096 more steps with a learning rate three times as large.", 4096, "0.003", 2),
    "gentle": ("Train 4,096 more steps with a learning rate one third as large.", 4096, "0.0003", 2),
    "longer": ("Train 4,096 more steps on worlds with 4 edits each.", 4096, "0.001", 4),
    "quick": ("Train 256 more steps with the same settings.", 256, "0.001", 2),
}
QUESTION = ("On fresh worlds with 32 edits each, is the child's error lower than the "
            "unchanged parent's?")

PUBLIC_PARENT_NAME = "buto-public-parent/1"
PUBLIC_PARENT = "sha256:14b7bd1e8a501cdb88980f128e589139ec2c8dcd6c946a87dc1e09b32cd60325"


def plan_facts(n: int, experiment: str) -> dict:
    """The settings of one admitted experiment, as the names an entry states."""
    what, updates, lr, horizon = EXPERIMENTS[experiment]
    p = f"e{n}.plan."
    return {
        p + "question": QUESTION,
        p + "intervention": what,
        p + "metric": METRIC,
        p + "train_updates": str(updates),
        p + "train_lr": lr,
        p + "train_horizon": str(horizon),
        p + "train_worlds": str(TRAIN_WORLDS),
        p + "train_batch": str(TRAIN_BATCH),
        p + "test_worlds": str(TEST_WORLDS),
        p + "test_horizon": str(TEST_HORIZON),
    }


def public_parent_bytes() -> bytes:
    """The shipped public parent, as stored-vector bytes."""
    data = resources.files("buto").joinpath("assets", "parent-1.npy").read_bytes()
    if sha256_ref(data) != PUBLIC_PARENT:
        raise RuntimeError("the shipped public parent does not match its pinned hash")
    return data


def build_public_parent() -> np.ndarray:
    """Rebuild the public parent from nothing. About 15 seconds. Same bytes everywhere."""
    def key(part: str) -> bytes:
        return stream.derive_key(PUBLIC_PARENT_NAME + "/" + part, b"")
    theta = model.fresh_model(key("init"))
    model.pretrain_reader(theta, key("reader-worlds"), key("reader-batches"), updates=8192)
    model.train_updater(theta, key("updater-worlds"), key("updater-batches"), updates=4096)
    return theta


def train_child(parent: np.ndarray, experiment: str, worlds_key: bytes, batches_key: bytes):
    """Run one admitted experiment. Returns (child, recorded losses)."""
    _what, updates, lr, horizon = EXPERIMENTS[experiment]
    child = parent.copy()
    losses = model.train_updater(child, worlds_key, batches_key, updates=updates, horizon=horizon,
                                 n_worlds=TRAIN_WORLDS, batch=TRAIN_BATCH, lr=float(lr))
    return child, np.array(losses, dtype=np.float64)


def parent_vector(data: bytes) -> np.ndarray:
    return npy.decode(data, model.N_PARAMS)
