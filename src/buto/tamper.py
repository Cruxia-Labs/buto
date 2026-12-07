# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Cruxia
"""Four forgeries of your own record, made with your own key.

    1. One digit of one recorded number is changed. Nothing is signed again.
    2. A refused false claim is admitted. Its rule is edited to agree with it, and
       every entry from there on is signed again with the real key.
    3. The prediction is flipped after the result is known. The investigator's reply,
       the prediction, the result and the conclusion are all edited to agree, and
       every entry is signed again with the real key.

    4. The same episode is run again with a trainer that cheats: the child is trained
       on data of the forger's choice. Every later number is honestly recomputed from
       that child. Nothing in the copy is inconsistent.

Forgeries 2, 3 and 4 carry valid signatures and a valid chain, and the published
receipt check accepts every entry. Forgeries 2 and 3 fail because buto computes the
numbers and the seeds again. Forgery 4 fails only because buto trains the child
again. Signatures prove who wrote a record. Recomputation proves what is true in it.
"""
from __future__ import annotations

import copy
import json
import os
import shutil

import er1_verify as er1

from . import receipt, rules
from .store import Record


class TamperError(Exception):
    pass


def _resign(entries: list, sk, root: str) -> list:
    """Sign a whole edited record again, fixing every link and every cited entry hash.

    `sk` is one key, or a map from public key to key for a record with several signers."""
    out, prev, renamed = [], root, {}
    for old in entries:
        body = copy.deepcopy(old)
        key = sk[old["signature"]["public_key"]] if isinstance(sk, dict) else sk
        asserts = body["action"]["asserts"]
        for name, value in asserts.items():
            asserts[name] = renamed.get(value, value)
        for rule in body["beliefs"]:
            rule["value"] = renamed.get(rule["value"], rule["value"])
        body["chain"]["prev_receipt_hash"] = prev
        body["decision"] = receipt.decide(body["beliefs"], asserts)
        pre = receipt.sha256_ref(receipt.canonical(body["beliefs"]))
        body["pre_state_root"] = pre
        body["post_state_root"] = pre if body["decision"]["verdict"] == "ALLOW" else None
        body["action_binding"] = {
            "tool": body["action"]["tool"],
            "args_hash": receipt.sha256_ref(receipt.canonical(
                {"tool": body["action"]["tool"], "asserts": asserts, "resource": body["action"]["resource"]})),
            "resource": body["action"]["resource"],
        }
        signed = receipt.sign(body, key)
        renamed[receipt.entry_hash(old)] = receipt.entry_hash(signed)
        out.append(signed)
        prev = receipt.entry_hash(signed)
    return out


def _copy(source: str, dest: str, entries: list | None = None) -> None:
    shutil.copytree(source, dest)
    if entries is not None:
        for i, entry in enumerate(entries):
            with open(os.path.join(dest, "receipts", f"{i:06d}.json"), "wb") as fh:
                fh.write(json.dumps(entry, indent=1, ensure_ascii=True).encode("ascii") + b"\n")


def _set_rule(entry: dict, name: str, value: str) -> None:
    for rule in entry["beliefs"]:
        if rule["entity"] == name:
            rule["value"] = value


def make(record: Record, sk, workdir: str) -> list:
    """Write the three forged copies under `workdir`. Returns [(title, what was done, folder)]."""
    me = receipt.public_key(sk)
    if not record.entries or any(e["signature"]["public_key"] != me for e in record.entries):
        raise TamperError("the forgeries re-sign every entry, so the record must be signed by your key only. "
                          "Run 'buto demo' and use that record.")
    kinds = [rules.kind_of(e) for e in record.entries]
    out = []

    # 1. one digit
    target = next((i for i, e in enumerate(record.entries)
                   if kinds[i] == "run.eval" and e["action"]["asserts"].get("eval.subject") == "child"), None)
    if target is None:
        raise TamperError("the record has no evaluation of a child yet")
    name = next(k for k in record.entries[target]["action"]["asserts"] if k.endswith(".metric.child.post_edit_mse"))
    value = record.entries[target]["action"]["asserts"][name]
    forged_value = value[:-1] + ("7" if value[-1] != "7" else "3")
    dest = os.path.join(workdir, "forgery-1")
    _copy(record.path, dest)
    path = os.path.join(dest, "receipts", f"{target:06d}.json")
    with open(path, encoding="ascii") as fh:
        text = fh.read()
    with open(path, "w", encoding="ascii") as fh:
        fh.write(text.replace(value, forged_value))
    out.append(("one digit changed", f"entry {target}: the child's error {value} is changed to {forged_value}; "
                "nothing is signed again", dest))

    # 2. admit a refused claim
    entries = copy.deepcopy(record.entries)
    claim = next((i for i, e in enumerate(entries) if kinds[i] == "claim.make"
                  and e["decision"]["verdict"] == "HALT" and e["decision"]["reason_code"] == "SUPERSEDED_VALUE"), None)
    if claim is None:
        raise TamperError("the record has no refused claim to admit; 'buto demo' records one")
    d = entries[claim]["decision"]
    _set_rule(entries[claim], d["entity"], d["proposed"])
    dest = os.path.join(workdir, "forgery-2")
    _copy(record.path, dest, _resign(entries, sk, record.root))
    out.append(("a refused claim admitted", f"entry {claim}: the claim that {d['entity']} is {d['proposed']} is "
                "admitted, its rule is edited to agree, and every entry is signed again with your key", dest))

    # 3. flip the prediction after the result
    entries = copy.deepcopy(record.entries)
    opened = kinds.index("episode.open")
    reply_ref = entries[opened]["action"]["asserts"]["mind.reply"]
    doc = rules.parse_reply(record.get_blob(reply_ref), ("experiment", "direction", "rationale"))
    doc["direction"] = "higher" if doc["direction"] == "lower" else "lower"
    new_reply = json.dumps(doc).encode("utf-8")
    dest = os.path.join(workdir, "forgery-3")
    _copy(record.path, dest)
    forged = Record.open(dest)
    entries[opened]["action"]["asserts"]["mind.reply"] = forged.put_blob(new_reply)
    for i, entry in enumerate(entries):
        asserts = entry["action"]["asserts"]
        for key in list(asserts):
            if kinds[i] == "prediction.record" and key.endswith(".pred.direction"):
                asserts[key] = doc["direction"]
                _set_rule(entry, key, doc["direction"])
            elif key.endswith(".result.prediction_held") and kinds[i] in ("result.deliver", "conclusion.revise"):
                asserts[key] = "no" if asserts[key] == "yes" else "yes"
                _set_rule(entry, key, asserts[key])
        if i > opened and kinds[i] == "episode.open":
            break
    for i, entry in enumerate(_resign(entries, sk, record.root)):
        with open(os.path.join(dest, "receipts", f"{i:06d}.json"), "wb") as fh:
            fh.write(json.dumps(entry, indent=1, ensure_ascii=True).encode("ascii") + b"\n")
    out.append(("the prediction flipped after the result", "the investigator's reply, the prediction, the result "
                "and the conclusion are edited to agree, and every entry is signed again with your key", dest))

    # 4. a child that was not trained the way the record says
    dest = os.path.join(workdir, "forgery-4")
    rigged_copy(record, sk, dest)
    out.append(("the child trained on data of the forger's choice", "the same episode is run again with a changed "
                "trainer; every later number is honestly recomputed from that child and signed with your key", dest))
    return out


def rigged_copy(record: Record, sk, dest: str) -> None:
    """Forgery 4: run the same episodes again with a trainer that cheats.

    The child is trained on data of the forger's choice, not on the data that the
    prediction's hash selects. The entry still states the right seeds. Every later number
    is honestly recomputed from that child, and every entry is signed with the real key.
    So everything in the copy is consistent, except that the child does not come from the
    training run the record describes. Only training again can show that."""
    from . import episode, experiments, minds, model, npy, stream, task
    from .compute import Compute
    kinds = [rules.kind_of(e) for e in record.entries]
    for e, kind in zip(record.entries, kinds):
        if kind == "episode.open" and e["action"]["asserts"].get("mind.id") != "scripted/1":
            raise TamperError("this forgery replays the built-in investigator only")
        if kind in ("operator.join", "replication.run"):
            raise TamperError("this forgery needs a record with one signer")
    forged = Record.create(dest, record.record_id)
    comp = Compute(forged.get_blob)

    def cheating_trainer(parent_ref, experiment, h_pred):
        parent = npy.decode(forged.get_blob(parent_ref), model.N_PARAMS)
        child, losses = experiments.train_child(parent, experiment,
                                                stream.derive_key("a forger/worlds", h_pred),
                                                stream.derive_key("a forger/order", h_pred))
        out = {"worlds_key": stream.derive_key("buto/train-worlds/1", h_pred).hex(),
               "batches_key": stream.derive_key("buto/train-batches/1", h_pred).hex(),
               "child": npy.encode(child), "losses": npy.encode(losses),
               "loss_first": task.fmt(losses[0]), "loss_last": task.fmt(losses[-1])}
        comp._vectors[receipt.sha256_ref(out["child"])] = child
        return out
    comp.train = cheating_trainer
    times = iter([e["created_at"] for e in record.entries])
    session = episode.Session(forged, sk, compute=comp, clock=lambda: next(times))
    mind = minds.get("scripted")
    for e, kind in zip(record.entries, kinds):
        a = e["action"]["asserts"]
        if kind == "episode.open":
            session.start(mind)
        elif kind == "run.train":
            session.run()
        elif kind == "conclusion.revise":
            session.conclude(mind)
        elif kind == "claim.make":
            f, cited = session.state.facts, {k: v for k, v in a.items() if k != "claim.by"}
            if "careless" in a["claim.by"]:
                n = session.state.last().n
                cited = {f"e{n}.metric.child.post_edit_mse": f[f"e{n}.metric.parent.post_edit_mse"]}
            session.claim(cited, a["claim.by"])


def receipts_accepted(path: str) -> tuple:
    """(how many entries the published receipt check accepts, how many entries there are)."""
    record = Record.open(path)
    good = sum(1 for e in record.entries if er1.verify(e)["ok"])
    return good, len(record.entries)
