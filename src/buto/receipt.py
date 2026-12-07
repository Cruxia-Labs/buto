# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Cruxia
"""Signed, chained entries. Each entry is one ER1 v1 receipt.

buto does not carry its own copy of the receipt rules. The canonical JSON, the hash
and the verdict rule come from the published `er1-verify` package, and every entry
buto writes is passed through that verifier before it is stored.

RECORD_SPEC.md section "Entries" is the rule; this file follows it.
"""
from __future__ import annotations

import base64
import hashlib

import er1_verify as er1
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from . import RECORD_FORMAT, __version__

SCHEMA_VERSION = "action-receipt/v0"
OPERATOR_VERSION = f"buto/{__version__}"
EXCLUSIONS = [
    "scientific_validity", "operator_identity", "investigator_identity",
    "machine_identity", "wall_clock_time", "record_completeness",
]


def sha256_ref(data: bytes) -> str:
    return "sha256:" + hashlib.sha256(data).hexdigest()


def ref_bytes(ref: str) -> bytes:
    """The 32 raw bytes named by a "sha256:<hex>" string."""
    if not (isinstance(ref, str) and ref.startswith("sha256:") and len(ref) == 71):
        raise ValueError("not a sha256 reference")
    return bytes.fromhex(ref[7:])


def canonical(value) -> bytes:
    return er1.canonical_json(value)


def entry_hash(entry: dict) -> str:
    """The hash that names an entry: SHA-256 of its canonical form with the signature removed."""
    return er1.receipt_hash(entry)


def b64url(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode("ascii")


def public_key(sk: Ed25519PrivateKey) -> str:
    raw = sk.public_key().public_bytes(encoding=serialization.Encoding.Raw,
                                       format=serialization.PublicFormat.Raw)
    return b64url(raw)


def equals(entity: str, value: str) -> dict:
    """The rule "this name must carry exactly this value"."""
    return {"belief_id": entity, "belief_class": "CERTIFIED", "entity": entity, "rule": "equals",
            "source_kind": "deterministic", "status": "active", "value": value}


def excludes(entity: str) -> dict:
    """The rule "this name must not appear"."""
    return {"belief_id": entity, "belief_class": "CERTIFIED", "entity": entity, "rule": "excludes",
            "source_kind": "deterministic", "status": "active", "value": ""}


def decide(beliefs: list, asserts: dict) -> dict:
    """The ER1 verdict for these rules and these stated values. First conflict wins."""
    for b in beliefs:
        ent = b["entity"]
        if ent not in asserts:
            continue
        if b["rule"] == "excludes":
            return {"verdict": "HALT", "reason_code": "BANNED_ENTITY", "conflicting_belief_id": b["belief_id"],
                    "entity": ent, "current": None, "proposed": asserts[ent]}
        if asserts[ent] != b["value"]:
            return {"verdict": "HALT", "reason_code": "SUPERSEDED_VALUE", "conflicting_belief_id": b["belief_id"],
                    "entity": ent, "current": b["value"], "proposed": asserts[ent]}
    return {"verdict": "ALLOW", "reason_code": "COHERENT", "conflicting_belief_id": None,
            "entity": None, "current": None, "proposed": None}


def receipt_id(root: str, seq: int) -> str:
    """An opaque id. It is derived, so a record does not depend on a random source."""
    h = hashlib.sha256(b"buto/receipt-id/1\x00" + root.encode("ascii") + seq.to_bytes(8, "big")).hexdigest()
    return f"{h[0:8]}-{h[8:12]}-{h[12:16]}-{h[16:20]}-{h[20:32]}"


def build(*, record: str, root: str, prev: str, seq: int, kind: str, asserts: dict, beliefs: list,
          created_at: str, sk: Ed25519PrivateKey) -> dict:
    """Assemble, decide, sign and self-check one entry."""
    return sign(assemble(record=record, root=root, prev=prev, seq=seq, kind=kind, asserts=asserts,
                         beliefs=beliefs, created_at=created_at), sk)


def assemble(*, record: str, root: str, prev: str, seq: int, kind: str, asserts: dict, beliefs: list,
             created_at: str, operator_version: str = OPERATOR_VERSION) -> dict:
    """The unsigned entry that follows from its place in the record, what it states, and the rules."""
    for k, v in asserts.items():
        if not isinstance(k, str) or not isinstance(v, str):
            raise TypeError("stated names and values must be strings")
    tool = "buto/" + kind
    resource = f"{RECORD_FORMAT}/{record}/{seq}"
    stated = dict(sorted(asserts.items()))
    decision = decide(beliefs, stated)
    pre = sha256_ref(canonical(beliefs))
    entry = {
        "schema_version": SCHEMA_VERSION,
        "receipt_id": receipt_id(root, seq),
        "created_at": created_at,
        "chain": {"prev_receipt_hash": prev, "chain_root_hash": root, "sequence_number": seq},
        "pre_state_root": pre,
        "post_state_root": pre if decision["verdict"] == "ALLOW" else None,
        "action": {"tool": tool, "asserts": stated, "resource": resource},
        "action_binding": {
            "tool": tool,
            "args_hash": sha256_ref(canonical({"tool": tool, "asserts": stated, "resource": resource})),
            "resource": resource,
        },
        "beliefs": beliefs,
        "decision": decision,
        "coverage": {"certified_modules": [RECORD_FORMAT], "exclusions": list(EXCLUSIONS)},
        "operator_version": operator_version,
        "key_tier": "ephemeral",
        "verification_tier": "local",
        "witnesses": [],
        "signature": None,
    }
    return entry


def sign(entry: dict, sk: Ed25519PrivateKey) -> dict:
    """Sign (or re-sign) an entry and confirm the published verifier accepts it."""
    body = dict(entry)
    body["signature"] = None
    digest = hashlib.sha256(canonical(body)).digest()
    body["signature"] = {"algorithm": "ed25519", "public_key": public_key(sk),
                         "signature": b64url(sk.sign(digest))}
    report = er1.verify(body)
    if not report["ok"]:
        raise RuntimeError("buto wrote an entry that er1-verify rejects: " + "; ".join(report["errors"]))
    return body
