# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Cruxia
"""The check. There is one kind of check, and it recomputes.

For every entry, in order:
  1. The published `er1-verify` must accept it: signature, format, and the verdict
     must follow from the rules written in the entry.
  2. buto computes again what an entry of this kind must state at this point of the
     record: the seeds from the prediction's hash, the training run, the test worlds,
     both models on those worlds, every measure, every rule. The entry must match.

Step 1 does not look at the numbers. Step 2 does. A record that fails stops at the
first bad entry, and the report names it.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field

import er1_verify as er1

from . import receipt, rules, view
from .compute import Compute
from .store import Record, RecordError

_FIELDS = {"schema_version", "receipt_id", "created_at", "chain", "pre_state_root", "post_state_root",
           "action", "action_binding", "beliefs", "decision", "coverage", "operator_version",
           "key_tier", "verification_tier", "witnesses", "signature"}
_TIME = re.compile(r"^[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}Z\Z")
_VERSION = re.compile(r"^buto/[0-9A-Za-z.+-]{1,32}\Z")
_MEANING = (
    (re.compile(r"\.train\.(worlds|batches)_key$"), "the training data does not derive from the recorded prediction"),
    (re.compile(r"\.draw\.key$"), "the test worlds do not derive from the hash they must derive from"),
    (re.compile(r"\.train\.child$"), "the child does not reproduce from its recorded training settings"),
    (re.compile(r"\.plan\.parent$"), "the parent is not the model this record must start from"),
)


@dataclass
class Report:
    ok: bool
    entries: int
    head: str
    problem: str | None = None
    bad_entry: int | None = None
    bad_kind: str | None = None
    counts: dict = field(default_factory=dict)
    state: rules.State | None = None
    compute: Compute | None = None


def _explain(actual: dict, expected: dict) -> str:
    """Say which part of an entry does not match its recomputation."""
    got, want = actual["action"]["asserts"], expected["action"]["asserts"]
    for name in sorted(set(got) | set(want)):
        if got.get(name) == want.get(name):
            continue
        for pattern, meaning in _MEANING:
            if pattern.search(name):
                return f"{meaning} ({name} is recorded as {got.get(name)}, recomputes to {want.get(name)})"
        if name not in want:
            return f"{name} is stated, but an entry of this kind does not state it here"
        if name not in got:
            return f"{name} is missing"
        return f"{name} is recorded as {got[name]}, recomputes to {want[name]}"
    if actual["beliefs"] != expected["beliefs"]:
        have = {b.get("entity"): b for b in actual["beliefs"] if isinstance(b, dict)}
        for b in expected["beliefs"]:
            other = have.get(b["entity"])
            if other != b:
                said = "nothing" if other is None else f"{other.get('rule')} {other.get('value')}"
                return (f"the rule for {b['entity']} is recorded as {said}, "
                        f"recomputes to {b['rule']} {b['value']}")
        return "the entry carries a rule that the gate does not apply here"
    for name in sorted(_FIELDS - {"signature"}):
        if actual.get(name) != expected.get(name):
            return f"the field '{name}' does not match its recomputation"
    return "the entry does not match its recomputation"


def _has_fraction(value) -> bool:
    """True if a number anywhere in the entry was written with a fraction or an exponent."""
    if isinstance(value, float):
        return True
    if isinstance(value, dict):
        return any(_has_fraction(v) for v in value.values())
    if isinstance(value, list):
        return any(_has_fraction(v) for v in value)
    return False


def check_entry(i: int, entry: dict, state: rules.State, prev: str, record: Record, compute: Compute):
    """None if entry `i` is right, else the problem in plain words."""
    report = er1.verify(entry)
    if not report["ok"]:
        return "the published receipt check (er1-verify) fails: " + "; ".join(report["errors"])
    if set(entry) != _FIELDS:
        return "the entry has a missing or an extra field"
    if set(entry["signature"]) != {"algorithm", "public_key", "signature"}:
        return "the signature has a missing or an extra field"
    if _has_fraction(entry):
        return "a number in the entry is not written as a plain integer"
    if not isinstance(entry["created_at"], str) or not _TIME.match(entry["created_at"]):
        return "created_at is not a UTC time like 2026-01-31T12:00:00Z"
    if not isinstance(entry["operator_version"], str) or not _VERSION.match(entry["operator_version"]):
        return "operator_version is not 'buto/<version>'"
    try:
        kind = rules.kind_of(entry)
        asserts = entry["action"]["asserts"]
        ctx = rules.Context(compute, record.get_blob, entry["signature"]["public_key"], prev, asserts)
        want_asserts, want_beliefs, blobs = rules.build(state, kind, rules.free_inputs(kind, asserts), ctx)
        expected = receipt.assemble(record=record.record_id, root=record.root, prev=prev, seq=i, kind=kind,
                                    asserts=want_asserts, beliefs=want_beliefs,
                                    created_at=entry["created_at"],
                                    operator_version=entry["operator_version"])
        actual = dict(entry)
        actual["signature"] = None
        if actual != expected:
            return _explain(actual, expected)
        for name in ("mind.prompt", "mind.reply"):      # the record must hold what its entries name
            if name in asserts:
                record.get_blob(asserts[name])
        for data in blobs:
            record.get_blob(receipt.sha256_ref(data))
    except (rules.RuleError, RecordError) as exc:
        return str(exc)
    except Exception as exc:      # an entry that cannot be checked is a failed entry, never a crash
        return f"the entry cannot be checked ({type(exc).__name__})"
    return None


def _training_jobs(entries: list) -> list:
    """Guess the training runs of a record so that they can run side by side.

    A wrong guess costs time only: the check asks for each run again by its exact inputs."""
    jobs, experiment, parent, h_pred = [], None, None, None
    for entry in entries:
        try:
            kind, a = rules.kind_of(entry), entry["action"]["asserts"]
            if entry["decision"]["verdict"] != "ALLOW":
                continue
            if kind == "episode.open":
                experiment = next(v for k, v in a.items() if k.endswith(".plan.experiment"))
                parent = next(v for k, v in a.items() if k.endswith(".plan.parent"))
            elif kind == "prediction.record":
                h_pred = receipt.ref_bytes(receipt.entry_hash(entry))
            elif kind == "run.train" and None not in (experiment, parent, h_pred):
                jobs.append((parent, experiment, h_pred))
        except Exception:
            continue
    return jobs


def verify(record: Record, on_entry=None, compute: Compute | None = None) -> Report:
    """Check a whole record. A `compute` from an earlier check may be passed to reuse its
    results; they are kept by content, so a result is reused only for identical inputs."""
    if compute is None:
        compute = Compute(record.get_blob)
    else:
        compute.rebind(record.get_blob)
    try:
        compute.warm(_training_jobs(record.entries))
    except Exception:
        pass
    state, prev, counts = rules.State(), record.root, {}
    for i, entry in enumerate(record.entries):
        problem = check_entry(i, entry, state, prev, record, compute)
        if problem:
            kind = entry.get("action", {}).get("tool", "?") if isinstance(entry.get("action"), dict) else "?"
            return Report(ok=False, entries=len(record.entries), head=record.head(), problem=problem,
                          bad_entry=i, bad_kind=str(kind).replace("buto/", ""), counts=counts,
                          state=state, compute=compute)
        rules.apply(state, entry)
        prev = state.head
        kind = rules.kind_of(entry)
        counts[kind] = counts.get(kind, 0) + 1
        if entry["decision"]["verdict"] == "HALT":
            counts["refused"] = counts.get("refused", 0) + 1
        if on_entry:
            on_entry(i, entry)
    return Report(ok=True, entries=len(record.entries), head=record.head(), counts=counts,
                  state=state, compute=compute)


def summary(record: Record, report: Report) -> str:
    """The human report. It contains no path, no host name and no key material."""
    lines = []
    if report.ok:
        c = report.counts
        lines.append(f"  entries       {report.entries}, each accepted by er1-verify and linked to the one before")
        lines.append(f"  recomputed    {c.get('run.train', 0)} training run(s), "
                     f"{c.get('draw.fresh', 0) + c.get('replication.run', 0)} set(s) of test worlds, "
                     f"{c.get('run.eval', 0) + 2 * c.get('replication.run', 0)} evaluation(s), and every stated number")
        if report.state.episodes:
            lines.append("  parent        buto-public-parent/1 (pinned); later parents follow from the record's results")
        for key, a, b in view.signer_runs(record.entries):
            lines.append(f"  signed        key {key[:12]}... " + (f"entry {a}" if a == b else f"entries {a} to {b}"))
        if c.get("refused"):
            lines.append(f"  refused       {c['refused']} entr{'y' if c['refused'] == 1 else 'ies'} recorded as refused")
        lines.append(f"PASS  {view.head_line(record.record_id, record.entries, record.root)}")
    else:
        lines.append(f"  entry {report.bad_entry} ({report.bad_kind}): {report.problem}")
        lines.append(f"FAIL  the record is not valid from entry {report.bad_entry} on")
    return "\n".join(lines)


def position_of(record: Record, head: str):
    """The entry number whose hash is `head`, or -1 for the record root, or None if absent.

    A check proves a chain up to its last entry. It cannot see entries that were cut off the
    end. If a head was published earlier, this says whether the record still contains it."""
    if head == record.root:
        return -1
    for i, entry in enumerate(record.entries):
        if receipt.entry_hash(entry) == head:
            return i
    return None
