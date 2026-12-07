# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Cruxia
"""The model, its arithmetic, and its training. Exact on every machine.

Why this file avoids fast matrix routines: a fast matrix product may add numbers in
a different order on a different processor, and the last digits then differ. buto
recomputes every number on another machine and compares exactly. So every sum here
has one fixed order, and the only operations are + - * / and square root on 64-bit
floats. Those are rounded the same way everywhere. There is no tanh, exp or log.

Three small networks share one flat vector of 4,912 numbers:

    encoder   16 -> 32 -> 16   world to inner state           (1,072 numbers, fixed)
    reader    16 -> 32 -> 16   inner state to reported world  (1,072 numbers, fixed)
    updater   16 (+ slot) -> 48 -> 32   how to change the inner state for one edit
                                                              (2,768 numbers, trained)

An edit names a slot and gives two new numbers. The model reads what it currently
believes is in that slot, takes the difference to the new numbers, and moves its
inner state along two directions that the updater chooses:

    state' = (state + d0 * diff0) + d1 * diff1

RECORD_SPEC.md section "Model" is the rule; this file is its reference code.
"""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from . import stream, task

OBS, LAT, HID, UH, SLOTS = 16, 16, 32, 48, 8

_LAYOUT = (
    ("enc_w1", (OBS, HID)), ("enc_b1", (HID,)), ("enc_w2", (HID, LAT)), ("enc_b2", (LAT,)),
    ("rd_w1", (LAT, HID)), ("rd_b1", (HID,)), ("rd_w2", (HID, OBS)), ("rd_b2", (OBS,)),
    ("up_wz", (LAT, UH)), ("up_a", (SLOTS, UH)), ("up_b1", (UH,)),
    ("up_w2", (UH, 2 * LAT)), ("up_b2", (2 * LAT,)),
)
N_FROZEN = 2 * (OBS * HID + HID + HID * LAT + LAT)          # 2,144: encoder + reader
N_TRAIN = LAT * UH + SLOTS * UH + UH + UH * 2 * LAT + 2 * LAT  # 2,768: updater
N_PARAMS = N_FROZEN + N_TRAIN                                # 4,912

LR, BETA1, BETA2, EPS = 1e-3, 0.9, 0.999, 1e-8


def unpack(theta: np.ndarray) -> dict:
    """Named views into the flat vector. Writing to `theta` changes the views."""
    if theta.shape != (N_PARAMS,) or theta.dtype != np.float64:
        raise ValueError("a model is one vector of 4,912 64-bit floats")
    out, at = {}, 0
    for name, shape in _LAYOUT:
        size = int(np.prod(shape))
        out[name] = theta[at:at + size].reshape(shape)
        at += size
    return out


# ---- fixed-order arithmetic ------------------------------------------------------------

def lin(x: np.ndarray, w: np.ndarray, b: np.ndarray) -> np.ndarray:
    """y[r, j] = ((x[r,0]*w[0,j] + x[r,1]*w[1,j]) + ... ) + b[j], added left to right."""
    acc = x[:, 0:1] * w[0]
    tmp = np.empty_like(acc)
    for i in range(1, w.shape[0]):
        np.multiply(x[:, i:i + 1], w[i], out=tmp)
        np.add(acc, tmp, out=acc)
    np.add(acc, b, out=acc)
    return acc


def back(g: np.ndarray, w: np.ndarray) -> np.ndarray:
    """out[r, i] = (g[r,0]*w[i,0] + g[r,1]*w[i,1]) + ..., added left to right."""
    acc = g[:, 0:1] * w[:, 0]
    tmp = np.empty_like(acc)
    for j in range(1, w.shape[1]):
        np.multiply(g[:, j:j + 1], w[:, j], out=tmp)
        np.add(acc, tmp, out=acc)
    return acc


def row_dot(a: np.ndarray, b: np.ndarray) -> np.ndarray:
    """out[r] = (a[r,0]*b[r,0] + a[r,1]*b[r,1]) + ..., added left to right."""
    p = a * b
    acc = p[:, 0].copy()
    for k in range(1, p.shape[1]):
        acc += p[:, k]
    return acc


def pair_sum(p: np.ndarray) -> np.ndarray:
    """Add over the batch by neighbours: (p0+p1), (p2+p3), ... and again, until one is left.

    The batch size must be a power of two."""
    n = p.shape[0]
    if n & (n - 1):
        raise ValueError("batch size must be a power of two")
    while p.shape[0] > 1:
        p = p[0::2] + p[1::2]
    return p[0]


def soft(a: np.ndarray) -> np.ndarray:
    """The curve between layers: a / (1 + |a|)."""
    return a / (1.0 + np.abs(a))


def soft_slope(a: np.ndarray, g: np.ndarray) -> np.ndarray:
    """Pass a gradient back through `soft`: g / ((1 + |a|) * (1 + |a|))."""
    q = 1.0 + np.abs(a)
    return g / (q * q)


# ---- forward ---------------------------------------------------------------------------

def encode(p: dict, world: np.ndarray) -> np.ndarray:
    return lin(soft(lin(world, p["enc_w1"], p["enc_b1"])), p["enc_w2"], p["enc_b2"])


def read(p: dict, state: np.ndarray):
    """The reported world for a state. Also returns the hidden sums, for training."""
    a = lin(state, p["rd_w1"], p["rd_b1"])
    return lin(soft(a), p["rd_w2"], p["rd_b2"]), a


def edit(p: dict, state: np.ndarray, report: np.ndarray, slot: np.ndarray, value: np.ndarray):
    """Apply one edit to every row. Returns the new state and what training needs."""
    rows = np.arange(state.shape[0])
    diff0 = value[:, 0] - report[rows, 2 * slot]
    diff1 = value[:, 1] - report[rows, 2 * slot + 1]
    pre = lin(state, p["up_wz"], p["up_b1"]) + p["up_a"][slot]
    hid = soft(pre)
    d = lin(hid, p["up_w2"], p["up_b2"])
    new = (state + d[:, 0::2] * diff0[:, None]) + d[:, 1::2] * diff1[:, None]
    return new, (slot, diff0, diff1, pre, hid, d)


def rollout(theta: np.ndarray, start: np.ndarray, slots: np.ndarray, values: np.ndarray) -> np.ndarray:
    """What the model reports after 0, 1, ..., horizon edits. Shape (count, horizon + 1, 16)."""
    p = unpack(theta)
    count, horizon = slots.shape
    out = np.empty((count, horizon + 1, OBS))
    state = encode(p, start)
    report, _ = read(p, state)
    out[:, 0] = report
    for t in range(horizon):
        state, _ = edit(p, state, report, slots[:, t], values[:, t])
        report, _ = read(p, state)
        out[:, t + 1] = report
    return out


# ---- training the updater --------------------------------------------------------------

def updater_grad(p: dict, state0, slots, values, correct, teach, want_loss: bool):
    """Loss and its gradient for the 2,768 updater numbers on one batch.

    state0  (B, 16)     encoder output for the starting worlds
    slots   (B, T)      edited slot per step
    values  (B, T, 2)   new numbers per step
    correct (B, T, 16)  the correct world after each edit
    teach   (B, T, 16)  encoder output for each correct world

    loss = 0.5 * mean(sq. error on the edited slot) + 0.5 * mean(sq. error on the other slots)
           + mean(sq. distance of the inner state to `teach`)
    """
    bsz, horizon = slots.shape
    rows = np.arange(bsz)
    c_addr = 1.0 / (bsz * horizon * 2)
    c_rest = 1.0 / (bsz * horizon * 14)
    c_lat = 2.0 / (bsz * horizon * 16)

    states, reads, steps = [state0], [read(p, state0)], []
    for t in range(horizon):
        new, kept = edit(p, states[-1], reads[-1][0], slots[:, t], values[:, t])
        states.append(new)
        reads.append(read(p, new))
        steps.append(kept)

    loss = None
    if want_loss:
        addr, rest, lat = [], [], []
        for t in range(horizon):
            err = reads[t + 1][0] - correct[:, t]
            sq = err * err
            hit = np.zeros((bsz, OBS), dtype=bool)
            hit[rows, 2 * slots[:, t]] = True
            hit[rows, 2 * slots[:, t] + 1] = True
            addr += sq[hit].tolist()
            rest += sq[~hit].tolist()
            gap = states[t + 1] - teach[:, t]
            lat += (gap * gap).reshape(-1).tolist()
        loss = (0.5 * (task.seq_sum(addr) / (bsz * horizon * 2))
                + 0.5 * (task.seq_sum(rest) / (bsz * horizon * 14))) \
            + task.seq_sum(lat) / (bsz * horizon * 16)

    grad = np.zeros(N_TRAIN)
    g = unpack_updater(grad)
    carry_state = None      # gradient reaching state t+1 from the step after it
    carry_report = None     # gradient reaching report t+1 from the step after it
    for t in reversed(range(horizon)):
        slot, diff0, diff1, pre, hid, d = steps[t]
        report, hidden = reads[t + 1]
        coef = np.full((bsz, OBS), c_rest)
        coef[rows, 2 * slot] = c_addr
        coef[rows, 2 * slot + 1] = c_addr
        g_report = (report - correct[:, t]) * coef
        if carry_report is not None:
            g_report = g_report + carry_report
        g_state = back(soft_slope(hidden, back(g_report, p["rd_w2"])), p["rd_w1"])
        g_state = g_state + (states[t + 1] - teach[:, t]) * c_lat
        if carry_state is not None:
            g_state = g_state + carry_state

        g_d = np.empty((bsz, 2 * LAT))
        g_d[:, 0::2] = g_state * diff0[:, None]
        g_d[:, 1::2] = g_state * diff1[:, None]
        g_pre = soft_slope(pre, back(g_d, p["up_w2"]))
        onehot = np.zeros((bsz, SLOTS))
        onehot[rows, slot] = 1.0

        g["up_w2"] += pair_sum(hid[:, :, None] * g_d[:, None, :])
        g["up_b2"] += pair_sum(g_d)
        g["up_wz"] += pair_sum(states[t][:, :, None] * g_pre[:, None, :])
        g["up_a"] += pair_sum(onehot[:, :, None] * g_pre[:, None, :])
        g["up_b1"] += pair_sum(g_pre)

        if t > 0:
            carry_report = np.zeros((bsz, OBS))
            carry_report[rows, 2 * slot] = -row_dot(g_state, d[:, 0::2])
            carry_report[rows, 2 * slot + 1] = -row_dot(g_state, d[:, 1::2])
            carry_state = g_state + back(g_pre, p["up_wz"])
    return loss, grad


def unpack_updater(vec: np.ndarray) -> dict:
    """Named views into a vector laid out like the updater part of a model."""
    out, at = {}, 0
    for name, shape in _LAYOUT[8:]:
        size = int(np.prod(shape))
        out[name] = vec[at:at + size].reshape(shape)
        at += size
    return out


@dataclass
class Adam:
    """The Adam rule with running products instead of powers (no pow())."""
    size: int
    lr: float = LR

    def __post_init__(self):
        self.m = np.zeros(self.size)
        self.v = np.zeros(self.size)
        self.p1 = 1.0
        self.p2 = 1.0

    def step(self, params: np.ndarray, grad: np.ndarray) -> None:
        self.m = BETA1 * self.m + (1.0 - BETA1) * grad
        self.v = BETA2 * self.v + (1.0 - BETA2) * (grad * grad)
        self.p1 = self.p1 * BETA1
        self.p2 = self.p2 * BETA2
        m_hat = self.m / (1.0 - self.p1)
        v_hat = self.v / (1.0 - self.p2)
        params -= (self.lr * m_hat) / (np.sqrt(v_hat) + EPS)


def train_updater(theta: np.ndarray, worlds_key: bytes, batches_key: bytes, *, updates: int,
                  horizon: int = 2, n_worlds: int = 4096, batch: int = 64, lr: float = LR,
                  loss_every: int = 64):
    """Train the updater part of `theta` in place. Returns the recorded losses.

    The training worlds come from `worlds_key`. The order in which they are used comes
    from `batches_key`. Nothing else is random.
    """
    start, slots, values = task.make_worlds(worlds_key, n_worlds, horizon)
    correct = task.answers(start, slots, values)[:, 1:]
    p = unpack(theta)
    state0 = encode(p, start)
    teach = encode(p, correct.reshape(-1, OBS)).reshape(n_worlds, horizon, LAT)
    order = stream.below(stream.words(batches_key, updates * batch), n_worlds).reshape(updates, batch)
    opt = Adam(N_TRAIN, lr)
    trained = theta[N_FROZEN:]
    losses = []
    for u in range(updates):
        idx = order[u]
        loss, grad = updater_grad(p, state0[idx], slots[idx], values[idx], correct[idx], teach[idx],
                                  want_loss=(u % loss_every == 0 or u == updates - 1))
        if loss is not None:
            losses.append(loss)
        opt.step(trained, grad)
    return losses


# ---- building a parent from nothing ----------------------------------------------------

def fresh_model(key: bytes) -> np.ndarray:
    """A new model from a stream key. The updater's last layer starts at zero."""
    w = stream.signed(stream.words(key, N_PARAMS))
    theta = np.zeros(N_PARAMS)
    p, src, at = unpack(theta), unpack(w), 0
    scale = {"enc_w1": 0.25, "enc_w2": 0.18, "rd_w1": 0.25, "rd_w2": 0.18, "up_wz": 0.25, "up_a": 0.25}
    for name, s in scale.items():
        p[name][:] = src[name] * s
    return theta


def pretrain_reader(theta: np.ndarray, worlds_key: bytes, batches_key: bytes, *, updates: int,
                    n_worlds: int = 4096, batch: int = 64, lr: float = LR) -> list:
    """Train encoder and reader so that read(encode(world)) returns the world."""
    start, _, _ = task.make_worlds(worlds_key, n_worlds, 0)
    order = stream.below(stream.words(batches_key, updates * batch), n_worlds).reshape(updates, batch)
    p = unpack(theta)
    opt = Adam(N_FROZEN, lr)
    trained = theta[:N_FROZEN]
    losses = []
    c = 2.0 / (batch * OBS)
    for u in range(updates):
        x = start[order[u]]
        a_e = lin(x, p["enc_w1"], p["enc_b1"])
        h_e = soft(a_e)
        z = lin(h_e, p["enc_w2"], p["enc_b2"])
        a_r = lin(z, p["rd_w1"], p["rd_b1"])
        h_r = soft(a_r)
        out = lin(h_r, p["rd_w2"], p["rd_b2"])
        err = out - x
        if u % 64 == 0 or u == updates - 1:
            losses.append(task.seq_sum((err * err).reshape(-1).tolist()) / (batch * OBS))
        g_out = err * c
        g_ar = soft_slope(a_r, back(g_out, p["rd_w2"]))
        g_z = back(g_ar, p["rd_w1"])
        g_ae = soft_slope(a_e, back(g_z, p["enc_w2"]))
        grad = np.concatenate([
            pair_sum(x[:, :, None] * g_ae[:, None, :]).reshape(-1), pair_sum(g_ae),
            pair_sum(h_e[:, :, None] * g_z[:, None, :]).reshape(-1), pair_sum(g_z),
            pair_sum(z[:, :, None] * g_ar[:, None, :]).reshape(-1), pair_sum(g_ar),
            pair_sum(h_r[:, :, None] * g_out[:, None, :]).reshape(-1), pair_sum(g_out),
        ])
        opt.step(trained, grad)
    return losses


# ---- a check of this machine ------------------------------------------------------------

SELF_TEST = "sha256:8d3020113f341639c0ffa5804f5c99912a8d352c3ad7fb2a5cc65db5e47ba6cb"


def self_test_value() -> str:
    """A small fixed run: new model, 8 reader steps, 8 updater steps. The hash of the result."""
    import hashlib

    def key(part: str) -> bytes:
        return stream.derive_key("buto/self-test/1/" + part, b"")
    theta = fresh_model(key("init"))
    pretrain_reader(theta, key("reader-worlds"), key("reader-batches"), updates=8, n_worlds=64, batch=16)
    train_updater(theta, key("updater-worlds"), key("updater-batches"), updates=8, n_worlds=64, batch=16)
    return "sha256:" + hashlib.sha256(theta.astype("<f8").tobytes()).hexdigest()


def self_test() -> bool:
    """True if this machine's arithmetic gives the reference result. If it does not, buto
    can say nothing about a record on this machine, and says so."""
    return self_test_value() == SELF_TEST
