# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Cruxia
"""The arithmetic: gradients are right, results are exact and repeatable, the parent is pinned."""
import hashlib

import numpy as np

from buto import experiments, model, npy, stream, task
from buto.receipt import sha256_ref


def key(name):
    return stream.derive_key("buto/test/" + name, b"")


def test_sizes():
    assert (model.N_FROZEN, model.N_TRAIN, model.N_PARAMS) == (2144, 2768, 4912)


def test_gradient_matches_finite_differences():
    theta = model.fresh_model(key("init"))
    theta[model.N_FROZEN:] += 0.05 * stream.signed(stream.words(key("nudge"), model.N_TRAIN))
    start, slots, values = task.make_worlds(key("worlds"), 8, 3)
    correct = task.answers(start, slots, values)[:, 1:]
    p = model.unpack(theta)
    z0 = model.encode(p, start)
    teach = model.encode(p, correct.reshape(-1, 16)).reshape(8, 3, 16)

    def loss_at(i, delta):
        old = theta[model.N_FROZEN + i]
        theta[model.N_FROZEN + i] = old + delta
        value, _ = model.updater_grad(p, z0, slots, values, correct, teach, True)
        theta[model.N_FROZEN + i] = old
        return value
    _, grad = model.updater_grad(p, z0, slots, values, correct, teach, True)
    scale = float(np.abs(grad).max())
    worst = 0.0
    for i in range(0, model.N_TRAIN, 23):          # every part of the updater is sampled
        numeric = (loss_at(i, 1e-5) - loss_at(i, -1e-5)) / 2e-5
        worst = max(worst, abs(numeric - grad[i]) / scale)
    assert worst < 1e-6, worst


def test_this_machine_matches_the_reference():
    assert model.self_test()


def test_training_is_exactly_repeatable_and_leaves_the_fixed_part_alone():
    parent = npy.decode(experiments.public_parent_bytes(), model.N_PARAMS)
    a, losses_a = experiments.train_child(parent, "quick", key("w"), key("b"))
    b, losses_b = experiments.train_child(parent, "quick", key("w"), key("b"))
    assert npy.encode(a) == npy.encode(b) and npy.encode(losses_a) == npy.encode(losses_b)
    assert (a[:model.N_FROZEN] == parent[:model.N_FROZEN]).all()
    assert not (a[model.N_FROZEN:] == parent[model.N_FROZEN:]).all()
    c, _ = experiments.train_child(parent, "quick", key("w"), key("other order"))
    assert npy.encode(c) != npy.encode(a)
    # pinned, so that another machine or another NumPy that differs is noticed at once
    assert hashlib.sha256(npy.encode(a)).hexdigest() == QUICK_CHILD


def test_shipped_parent_is_the_pinned_parent():
    assert sha256_ref(experiments.public_parent_bytes()) == experiments.PUBLIC_PARENT


def test_public_parent_rebuilds_from_nothing():
    assert sha256_ref(npy.encode(experiments.build_public_parent())) == experiments.PUBLIC_PARENT


def test_example_values():
    import json
    import os
    doc = json.load(open(os.path.join(os.path.dirname(__file__), "data", "example-values.json")))
    start, slots, values = task.make_worlds(stream.derive_key("buto/example/1", b""), 256, 32)
    assert task.worlds_digest(start, slots, values) == doc["digest"]
    parent = npy.decode(experiments.public_parent_bytes(), model.N_PARAMS)
    m = task.measures(model.rollout(parent, start, slots, values), task.answers(start, slots, values), slots)
    assert {k: task.fmt(v) for k, v in m["measures"].items()} == doc["measures"]


QUICK_CHILD = "97a5aec3bcc4e07b00f4d8fa90cb4fc04b655e3534559076621d16b2342a10ad"
