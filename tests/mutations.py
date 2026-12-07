# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Cruxia
"""Ways to damage or forge the example record. Each one must be caught.

    expect "fail"        the checker reads the record and rejects it (exit 1)
    expect "unreadable"  the folder is not a record at all (exit 2)

`entry` is the entry at which the Python checker stops. `python_only` marks the few
forgeries that only retraining can catch; the second checker does not retrain, and
RECORD_SPEC.md section 17 says so.

    python3 tests/mutations.py OUT_DIR     # write every mutated record and expected.json
"""
from __future__ import annotations

import copy
import json
import os
import shutil
import sys
from collections import namedtuple

HERE = os.path.dirname(os.path.abspath(__file__))
try:
    import buto  # noqa: F401  (the installed package, if there is one)
except ImportError:
    sys.path.insert(0, os.path.join(os.path.dirname(HERE), "src"))

from buto import keys, receipt, rules, tamper  # noqa: E402

EXAMPLE = os.path.join(HERE, "data", "example-record")
ROOT_ID = "00000000000000000000000000000001"
_SK = [keys.from_phrase("buto example key: first"), keys.from_phrase("buto example key: second")]
KEYS = {receipt.public_key(k): k for k in _SK}
THIRD = keys.from_phrase("buto example key: third")

Mutation = namedtuple("Mutation", "name expect entry python_only apply")
MUTATIONS = []


def mutation(name, expect="fail", entry=None, python_only=False):
    def register(fn):
        MUTATIONS.append(Mutation(name, expect, entry, python_only, fn))
        return fn
    return register


# ---- helpers ------------------------------------------------------------------------------

def _path(d, i):
    return os.path.join(d, "receipts", f"{i:06d}.json")


def load(d):
    out = []
    while os.path.exists(_path(d, len(out))):
        with open(_path(d, len(out)), encoding="ascii") as fh:
            out.append(json.load(fh))
    return out


def save(d, entries):
    shutil.rmtree(os.path.join(d, "receipts"))
    os.makedirs(os.path.join(d, "receipts"))
    for i, e in enumerate(entries):
        with open(_path(d, i), "wb") as fh:
            fh.write(json.dumps(e, indent=1, ensure_ascii=True).encode("ascii") + b"\n")


def root_of(d):
    with open(os.path.join(d, "manifest.json"), "rb") as fh:
        return receipt.sha256_ref(receipt.canonical(json.loads(fh.read())))


def resign(d, entries, sk=None):
    """Write the edited entries back with valid links and valid signatures."""
    save(d, tamper._resign(entries, sk or KEYS, root_of(d)))


def renumber(d, entries):
    root = root_of(d)
    for i, e in enumerate(entries):
        e["chain"]["sequence_number"] = i
        e["action"]["resource"] = f"buto-record/1/{ROOT_ID}/{i}"
        e["receipt_id"] = receipt.receipt_id(root, i)
    return entries


def state(e, name, value, rule=True):
    """Change what an entry states, and (by default) edit its rule to agree."""
    e["action"]["asserts"][name] = value
    if rule:
        for b in e["beliefs"]:
            if b["entity"] == name:
                b["value"] = value


def edit_file(d, i, fn):
    with open(_path(d, i), encoding="ascii") as fh:
        doc = json.load(fh)
    fn(doc)
    with open(_path(d, i), "wb") as fh:
        fh.write(json.dumps(doc, indent=1, ensure_ascii=True).encode("ascii") + b"\n")


def put_blob(d, data: bytes) -> str:
    ref = receipt.sha256_ref(data)
    with open(os.path.join(d, "blobs", "sha256", ref[7:]), "wb") as fh:
        fh.write(data)
    return ref


def blob_path(d, ref):
    return os.path.join(d, "blobs", "sha256", ref[7:])


def other_digit(text):
    return text[:-1] + ("7" if text[-1] != "7" else "3")


def resigned(name, entry, python_only=False):
    """Register a forgery: edit the entries, then sign everything again with the real keys."""
    def register(fn):
        def apply(d):
            entries = load(d)
            out = fn(entries, d)
            resign(d, out if out is not None else entries)
        MUTATIONS.append(Mutation(name, "fail", entry, python_only, apply))
        return fn
    return register


CHILD = "e1.metric.child.post_edit_mse"
PARENT = "e1.metric.parent.post_edit_mse"

# ---- A. edits with nothing signed again ---------------------------------------------------

@mutation("one digit of a recorded number", entry=5)
def _(d):
    edit_file(d, 5, lambda e: e["action"]["asserts"].__setitem__(CHILD, other_digit(e["action"]["asserts"][CHILD])))


@mutation("the time of an entry", entry=3)
def _(d):
    edit_file(d, 3, lambda e: e.__setitem__("created_at", "2026-01-01T00:00:59Z"))


@mutation("a refusal relabelled as accepted", entry=9)
def _(d):
    edit_file(d, 9, lambda e: e["decision"].__setitem__("verdict", "ALLOW"))


@mutation("a rule removed", entry=5)
def _(d):
    edit_file(d, 5, lambda e: e["beliefs"].pop())


@mutation("one character of a signature", entry=2)
def _(d):
    def fn(e):
        s = e["signature"]["signature"]
        e["signature"]["signature"] = ("A" if s[0] != "A" else "B") + s[1:]
    edit_file(d, 2, fn)


@mutation("the public key swapped for the other key", entry=4)
def _(d):
    edit_file(d, 4, lambda e: e["signature"].__setitem__("public_key", receipt.public_key(_SK[1])))


@mutation("the entry number inside an entry", entry=6)
def _(d):
    edit_file(d, 6, lambda e: e["chain"].__setitem__("sequence_number", 7))


@mutation("the link to the entry before", entry=6)
def _(d):
    edit_file(d, 6, lambda e: e["chain"].__setitem__("prev_receipt_hash", "sha256:" + "0" * 64))


@mutation("an extra field on an entry", entry=1)
def _(d):
    edit_file(d, 1, lambda e: e.__setitem__("note", "added later"))


@mutation("the signature removed", entry=0)
def _(d):
    edit_file(d, 0, lambda e: e.__setitem__("signature", None))


# ---- B. the folder --------------------------------------------------------------------------

@mutation("an entry file deleted from the middle", expect="unreadable")
def _(d):
    os.remove(_path(d, 5))


@mutation("two entry files swapped", entry=4)
def _(d):
    os.rename(_path(d, 4), _path(d, 4) + ".tmp")
    os.rename(_path(d, 5), _path(d, 4))
    os.rename(_path(d, 4) + ".tmp", _path(d, 5))


@mutation("the last entry copied onto the end", entry=22)
def _(d):
    shutil.copy(_path(d, 21), _path(d, 22))


@mutation("an extra file in the record", expect="unreadable")
def _(d):
    with open(os.path.join(d, "RECORD.md"), "w") as fh:
        fh.write("trust me\n")


@mutation("an extra file among the entries", expect="unreadable")
def _(d):
    with open(os.path.join(d, "receipts", "notes.json"), "w") as fh:
        fh.write("{}\n")


@mutation("one byte of the child's stored numbers", expect="unreadable")
def _(d):
    ref = load(d)[2]["action"]["asserts"]["e1.train.child"]
    with open(blob_path(d, ref), "r+b") as fh:
        fh.seek(200)
        byte = fh.read(1)
        fh.seek(200)
        fh.write(bytes([byte[0] ^ 1]))


@mutation("the child's stored numbers deleted", entry=2)
def _(d):
    os.remove(blob_path(d, load(d)[2]["action"]["asserts"]["e1.train.child"]))


@mutation("the investigator's prompt deleted", entry=0)
def _(d):
    os.remove(blob_path(d, load(d)[0]["action"]["asserts"]["mind.prompt"]))


@mutation("the investigator's reply deleted", entry=0)
def _(d):
    os.remove(blob_path(d, load(d)[0]["action"]["asserts"]["mind.reply"]))


@mutation("the public parent deleted", entry=0)
def _(d):
    os.remove(blob_path(d, load(d)[0]["action"]["asserts"]["e1.plan.parent"]))


@mutation("the record id in the manifest", entry=0)
def _(d):
    with open(os.path.join(d, "manifest.json"), "w") as fh:
        fh.write('{"format":"buto-record/1","record":"00000000000000000000000000000002"}\n')


@mutation("an extra key in the manifest", expect="unreadable")
def _(d):
    with open(os.path.join(d, "manifest.json"), "w") as fh:
        fh.write('{"format":"buto-record/1","note":"x","record":"%s"}\n' % ROOT_ID)


@mutation("another format name in the manifest", expect="unreadable")
def _(d):
    with open(os.path.join(d, "manifest.json"), "w") as fh:
        fh.write('{"format":"buto-record/2","record":"%s"}\n' % ROOT_ID)


@mutation("a symbolic link among the blobs", expect="unreadable")
def _(d):
    os.symlink(os.path.join(d, "manifest.json"), os.path.join(d, "blobs", "sha256", "f" * 64))


@mutation("an entry file that is not JSON", expect="unreadable")
def _(d):
    with open(_path(d, 3), "w") as fh:
        fh.write("not json\n")


@mutation("an entry file with a repeated key", expect="unreadable")
def _(d):
    with open(_path(d, 3), encoding="ascii") as fh:
        text = fh.read()
    with open(_path(d, 3), "w", encoding="ascii") as fh:
        fh.write(text.replace('"schema_version"', '"created_at": "2026-01-01T00:00:00Z",\n "schema_version"', 1))


# ---- C. forgeries with every entry signed again -------------------------------------------

@resigned("a refused claim admitted, its rule edited to agree", 9)
def _(es, d):
    dec = es[9]["decision"]
    state(es[9], dec["entity"], dec["proposed"])


@resigned("the prediction flipped after the result", 2)
def _(es, d):
    with open(blob_path(d, es[0]["action"]["asserts"]["mind.reply"]), "rb") as fh:
        doc = json.loads(fh.read())
    doc["direction"] = "higher"
    es[0]["action"]["asserts"]["mind.reply"] = put_blob(d, json.dumps(doc).encode("ascii"))
    state(es[1], "e1.pred.direction", "higher")
    for i in (6, 8):
        state(es[i], "e1.result.prediction_held", "no")


@resigned("the child's error, with its rule", 5)
def _(es, d):
    state(es[5], CHILD, other_digit(es[5]["action"]["asserts"][CHILD]))


@resigned("the parent's error, with its rule", 4)
def _(es, d):
    state(es[4], PARENT, other_digit(es[4]["action"]["asserts"][PARENT]))


@resigned("the child given the parent's number in its own evaluation", 5)
def _(es, d):
    state(es[5], CHILD, es[4]["action"]["asserts"][PARENT])


@resigned("the key of the test worlds", 3)
def _(es, d):
    state(es[3], "e1.draw.key", "ab" * 32)


@resigned("the digest of the test worlds", 3)
def _(es, d):
    state(es[3], "e1.draw.digest", "sha256:" + "cd" * 32)


@resigned("the key of the training worlds", 2)
def _(es, d):
    state(es[2], "e1.train.worlds_key", "ab" * 32)


@resigned("the key of the training order", 2)
def _(es, d):
    state(es[2], "e1.train.batches_key", "ab" * 32)


@resigned("the parent passed off as the child", 2)
def _(es, d):
    state(es[2], "e1.train.child", es[0]["action"]["asserts"]["e1.plan.parent"])


@resigned("the last recorded loss", 2)
def _(es, d):
    state(es[2], "e1.train.loss_last", other_digit(es[2]["action"]["asserts"]["e1.train.loss_last"]))


@resigned("the hash of the loss record", 2)
def _(es, d):
    state(es[2], "e1.train.losses", put_blob(d, b"not the loss record"))


@resigned("the direction of the result", 6)
def _(es, d):
    state(es[6], "e1.result.direction", "higher")


@resigned("held or failed", 6)
def _(es, d):
    state(es[6], "e1.result.prediction_held", "no")


@resigned("the count of worlds where the child is better", 6)
def _(es, d):
    state(es[6], "e1.result.worlds_child_better", "255")


@resigned("who the result was delivered to", 6)
def _(es, d):
    state(es[6], "e1.result.to", "someone/else")


@resigned("the number of training steps in the plan", 0)
def _(es, d):
    state(es[0], "e1.plan.train_updates", "8192")


@resigned("the parent in the plan", 0)
def _(es, d):
    state(es[0], "e1.plan.parent", es[2]["action"]["asserts"]["e1.train.child"])


@resigned("the question in the plan", 0)
def _(es, d):
    state(es[0], "e1.plan.question", "Is the child better on the training worlds?")


@resigned("an experiment that is not admitted", 0)
def _(es, d):
    state(es[0], "e1.plan.experiment", "secret")


@resigned("the delivery that a conclusion cites", 8)
def _(es, d):
    state(es[8], "cites.e1", "sha256:" + "12" * 32)


@resigned("the hash of the rendered conclusion", 8)
def _(es, d):
    state(es[8], "concl.rendered", "sha256:" + "34" * 32)


@resigned("a contradicting conclusion admitted", 7)
def _(es, d):
    state(es[7], "e1.result.prediction_held", "no")


@resigned("a conclusion with a typed number admitted", 8)
def _(es, d):
    doc = {"statement": "The error fell by 0.0001.", "direction_observed": "lower", "prediction_held": "yes"}
    a = es[8]["action"]["asserts"]
    for name in [n for n in a if rules.FACT.match(n) and ".result." not in n]:
        del a[name]
    es[8]["beliefs"] = [b for b in es[8]["beliefs"] if b["entity"] in a]
    a["mind.reply"] = put_blob(d, json.dumps(doc).encode("ascii"))
    state(es[8], "concl.statement", receipt.sha256_ref(doc["statement"].encode("ascii")))
    state(es[8], "concl.rendered", receipt.sha256_ref(doc["statement"].encode("ascii")))


@resigned("the statement of a conclusion replaced", 8)
def _(es, d):
    doc = {"statement": "Everything went as I said.", "direction_observed": "lower", "prediction_held": "yes"}
    es[8]["action"]["asserts"]["mind.reply"] = put_blob(d, json.dumps(doc).encode("ascii"))


@resigned("the head that a join names", 10)
def _(es, d):
    state(es[10], "join.head", "sha256:" + "56" * 32)


@resigned("a number in a replication", 11)
def _(es, d):
    name = "r11.metric.child.post_edit_mse"
    state(es[11], name, other_digit(es[11]["action"]["asserts"][name]))


@resigned("the key of the replication worlds", 11)
def _(es, d):
    state(es[11], "r11.draw.key", "ab" * 32)


@resigned("the result of a replication", 11)
def _(es, d):
    state(es[11], "r11.result.prediction_held", "no")


@resigned("a replication of an episode that does not exist yet", 11)
def _(es, d):
    es[11]["action"]["asserts"]["r11.episode"] = "2"


@resigned("the second episode started from the public parent again", 12)
def _(es, d):
    state(es[12], "e2.plan.parent", es[0]["action"]["asserts"]["e1.plan.parent"])


@resigned("the name of the second episode's parent", 12)
def _(es, d):
    state(es[12], "e2.plan.parent_name", "e1.parent")


@resigned("an extra stated name", 3)
def _(es, d):
    es[3]["action"]["asserts"]["e1.draw.note"] = "chosen with care"


@resigned("a required name left out", 4)
def _(es, d):
    del es[4]["action"]["asserts"]["e1.metric.parent.overall_mse"]
    es[4]["beliefs"] = [b for b in es[4]["beliefs"] if b["entity"] != "e1.metric.parent.overall_mse"]


@resigned("all rules removed from an entry", 5)
def _(es, d):
    es[5]["beliefs"] = []


@resigned("two rules in the wrong order", 5)
def _(es, d):
    es[5]["beliefs"][0], es[5]["beliefs"][1] = es[5]["beliefs"][1], es[5]["beliefs"][0]


@resigned("a rule changed from equals to excludes on a name that is not stated", 5)
def _(es, d):
    es[5]["beliefs"].append(receipt.excludes("zz.unused"))


@resigned("another program named as the writer", 4)
def _(es, d):
    es[4]["operator_version"] = "other/1.0"


@resigned("a time that is not a time", 4)
def _(es, d):
    es[4]["created_at"] = "yesterday"


@resigned("the list of things not certified emptied", 4)
def _(es, d):
    es[4]["coverage"]["exclusions"] = []


@resigned("a higher key tier claimed", 4)
def _(es, d):
    es[4]["key_tier"] = "org"


@resigned("a witness added", 4)
def _(es, d):
    es[4]["witnesses"] = [{"name": "someone important"}]


@resigned("another receipt id", 4)
def _(es, d):
    es[4]["receipt_id"] = "00000000-0000-0000-0000-000000000000"


@resigned("another resource", 4)
def _(es, d):
    es[4]["action"]["resource"] = f"buto-record/1/{ROOT_ID}/40"


@resigned("another kind on the same content", 4)
def _(es, d):
    es[4]["action"]["tool"] = "buto/draw.fresh"


@resigned("a kind that does not exist", 4)
def _(es, d):
    es[4]["action"]["tool"] = "buto/run.guess"


@resigned("a refused opening admitted", 21)
def _(es, d):
    es[21]["action"]["asserts"]["check.reply"] = "pass"


@resigned("an accepted claim with another value, its rule edited to agree", 20)
def _(es, d):
    state(es[20], "e2.result.prediction_held", "yes")


@resigned("the investigator renamed after the fact", 1)
def _(es, d):
    es[0]["action"]["asserts"]["mind.id"] = "a famous model"


@resigned("the investigator's reply swapped for another valid reply", 0)
def _(es, d):
    doc = {"experiment": "gentle", "direction": "lower", "rationale": "A smaller step is safer."}
    es[0]["action"]["asserts"]["mind.reply"] = put_blob(d, json.dumps(doc).encode("ascii"))


@mutation("later entries signed by a key that never joined", entry=12)
def _(d):
    es = load(d)
    sk = dict(KEYS)
    sk["third"] = THIRD
    for e in es[12:]:
        e["signature"]["public_key"] = "third"       # tells the signer which key to use
    resign(d, es, sk)


@mutation("the join removed", entry=10)
def _(d):
    es = load(d)
    del es[10]
    resign(d, renumber(d, es))


@mutation("the prediction removed", entry=1)
def _(d):
    es = load(d)
    del es[1]
    resign(d, renumber(d, es))


@mutation("the child evaluated before the parent", entry=4)
def _(d):
    es = load(d)
    es[4], es[5] = es[5], es[4]
    resign(d, renumber(d, es))


@mutation("the result delivered before the child was evaluated", entry=5)
def _(d):
    es = load(d)
    del es[5]
    resign(d, renumber(d, es))


@mutation("a second episode opened before the first was concluded", entry=7)
def _(d):
    es = load(d)
    es = es[:7] + es[12:]
    resign(d, renumber(d, es))


@mutation("the first operator joins its own record", entry=10)
def _(d):
    es = load(d)
    sk = dict(KEYS)
    sk[receipt.public_key(_SK[1])] = _SK[0]
    resign(d, es, sk)


@resigned("a line feed after the writer's name", 4)
def _(es, d):
    es[4]["operator_version"] = es[4]["operator_version"] + "\n"


@resigned("a line feed after a label", 10)
def _(es, d):
    es[10]["action"]["asserts"]["join.name"] = "second\n"


@mutation("an extra key inside a signature", entry=3)
def _(d):
    edit_file(d, 3, lambda e: e["signature"].__setitem__("note", "unsigned"))


@mutation("an entry number written with a fraction", entry=4)
def _(d):
    with open(_path(d, 4), encoding="ascii") as fh:
        text = fh.read()
    assert '"sequence_number": 4' in text
    with open(_path(d, 4), "w", encoding="ascii") as fh:
        fh.write(text.replace('"sequence_number": 4', '"sequence_number": 4.0'))


@mutation("a stray blob that does not hash to its name", expect="unreadable")
def _(d):
    with open(os.path.join(d, "blobs", "sha256", "0" * 64), "wb") as fh:
        fh.write(b"junk")


@mutation("an empty extra folder", expect="unreadable")
def _(d):
    os.makedirs(os.path.join(d, "drafts"))


@mutation("a replication by a key that joined before the result existed", entry=22)
def _(d):
    from buto import episode, store
    record = store.Record.open(d)
    st = episode.replay(record)
    st.episodes[1].deliver_seq = 0            # pretend the rule is met, to write the forbidden entry
    episode.Session(record, _SK[1], state=st, clock=lambda: "2026-01-01T00:01:00Z").replicate(2)


def materialize(out_dir: str) -> dict:
    """Write every mutated record under `out_dir`. Returns {name: {expect, entry, python_only}}."""
    os.makedirs(out_dir, exist_ok=True)
    expected = {}
    for n, m in enumerate(MUTATIONS):
        folder = f"m{n:02d}"
        dest = os.path.join(out_dir, folder)
        shutil.rmtree(dest, ignore_errors=True)
        shutil.copytree(EXAMPLE, dest)
        m.apply(dest)
        expected[folder] = {"what": m.name, "expect": m.expect, "entry": m.entry, "python_only": m.python_only}
    return expected


if __name__ == "__main__":
    target = sys.argv[1]
    doc = materialize(target)
    with open(os.path.join(target, "expected.json"), "w", encoding="ascii") as fh:
        json.dump(doc, fh, indent=1, sort_keys=True)
        fh.write("\n")
    print(f"{len(doc)} mutated records written")
