# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Cruxia
"""The writer. It appends entries to a record, one step of an episode at a time.

Only this file writes entries, and every entry goes through `rules.build`, which
computes what the entry must state. An investigator returns text; it never writes.
"""
from __future__ import annotations

import datetime
import platform

import er1_verify as er1
import numpy as np

from . import experiments, receipt, rules, view
from .compute import Compute
from .store import Record


def utc_now() -> str:
    return datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def runtime() -> dict:
    """What ran the training. Recorded for the reader; never enforced. No host or user name."""
    return {"runtime.python": platform.python_version(), "runtime.numpy": np.__version__,
            "runtime.platform": f"{platform.system()}-{platform.machine()}"}


def replay(record: Record) -> rules.State:
    """Rebuild the state of a record you are about to extend, without recomputing its numbers.

    This checks signatures and links only. It is not a verification; `buto verify` is."""
    state, prev = rules.State(), record.root
    for i, entry in enumerate(record.entries):
        report = er1.verify(entry)
        chain = entry.get("chain", {})
        if (not report["ok"] or chain.get("prev_receipt_hash") != prev
                or chain.get("chain_root_hash") != record.root or chain.get("sequence_number") != i):
            raise rules.RuleError(f"entry {i} is not signed or linked correctly; run 'buto verify'")
        rules.apply(state, entry)
        prev = state.head
    return state


class Session:
    def __init__(self, record: Record, sk, state: rules.State | None = None,
                 compute: Compute | None = None, clock=utc_now):
        self.record, self.sk, self.clock = record, sk, clock
        self.signer = receipt.public_key(sk)
        self.compute = compute or Compute(record.get_blob)
        self.state = state if state is not None else replay(record)

    def append(self, kind: str, free: dict | None = None) -> dict:
        prev = self.state.head or self.record.root
        ctx = rules.Context(self.compute, self.record.get_blob, self.signer, prev)
        asserts, beliefs, blobs = rules.build(self.state, kind, free or {}, ctx)
        for data in blobs:
            self.record.put_blob(data)
        entry = receipt.build(record=self.record.record_id, root=self.record.root, prev=prev,
                              seq=self.state.seq, kind=kind, asserts=asserts, beliefs=beliefs,
                              created_at=self.clock(), sk=self.sk)
        self.record.append(entry)
        rules.apply(self.state, entry)
        return entry

    # ---- the steps of an episode ---------------------------------------------------------
    def start(self, mind) -> list:
        """Ask the mind for an experiment and a prediction. Returns the entries written."""
        last = self.state.last()
        if last is not None and last.phase != "concluded":      # check the order before asking anyone
            raise rules.RuleError("the episode before this one has no accepted conclusion yet")
        if not self.state.episodes:
            self.record.put_blob(experiments.public_parent_bytes())
        prompt = view.start_prompt(self.state, self.record.entries, self.record.get_blob)
        reply = mind.start(prompt, self.state)
        opened = self.append("episode.open", {"mind.id": mind.id,
                                              "mind.prompt": self.record.put_blob(prompt.encode("utf-8")),
                                              "mind.reply": self.record.put_blob(reply)})
        if opened["decision"]["verdict"] != "ALLOW":
            return [opened]
        return [opened, self.append("prediction.record")]

    def run(self, on_step=None) -> list:
        """Train, draw the fresh worlds, evaluate parent and child, deliver the result."""
        out = []
        for kind, free in (("run.train", runtime()), ("draw.fresh", None), ("run.eval", None),
                           ("run.eval", None), ("result.deliver", None)):
            out.append(self.append(kind, free))
            if on_step:
                on_step(out[-1])
        return out

    def conclude(self, mind) -> dict:
        last = self.state.last()
        if last is None or last.phase not in ("delivered", "concluded"):
            raise rules.RuleError("a conclusion needs a delivered result")
        prompt = view.conclude_prompt(self.state, self.record.entries, self.record.get_blob)
        reply = mind.conclude(prompt, self.state)
        return self.append("conclusion.revise", {"mind.id": mind.id,
                                                 "mind.prompt": self.record.put_blob(prompt.encode("utf-8")),
                                                 "mind.reply": self.record.put_blob(reply)})

    def claim(self, cited: dict, by: str) -> dict:
        return self.append("claim.make", {"claim.by": by, **cited})

    def join(self, name: str) -> dict:
        return self.append("operator.join", {"join.name": name})

    def replicate(self, episode: int) -> dict:
        return self.append("replication.run", {f"r{self.state.seq}.episode": str(episode)})
