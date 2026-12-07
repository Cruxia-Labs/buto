# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Cruxia
"""The number stream, the vector format, the entries and the record folder."""
import hashlib
import io
import os
import zipfile

import er1_verify as er1
import numpy as np
import pytest

from buto import keys, npy, receipt, store, stream, task

KEY = stream.derive_key("buto/example/1", b"")


def test_stream_fixed_values():
    assert KEY.hex() == "da1500b002be2abb9949ba10af9e65b493e3bb2b79f2465004a2c387cf5d5e18"
    w = stream.words(KEY, 6)
    assert [int(x) for x in w] == [17409851729723502178, 591396146463266433, 13044002620606204977,
                                   3020970864092964857, 16874107765238409314, 12687734692004952320]
    assert [repr(float(x)) for x in stream.signed(w[:3])] == [
        "0.8875799068016736", "-0.9358807013204973", "0.41423359791678593"]
    assert [int(x) for x in stream.below(w, 8)] == [2, 1, 1, 1, 2, 0]


def test_stream_is_a_prefix_stream():
    assert np.array_equal(stream.words(KEY, 5), stream.words(KEY, 1001)[:5])


def test_worlds_fixed_digest_and_answers():
    start, slots, values = task.make_worlds(KEY, 4, 3)
    assert task.worlds_digest(start, slots, values) == \
        "sha256:3f9255300f537db5f9a3e59837b62ea0e898d2409bf1cce5aa5e1158eeba901f"
    ans = task.answers(start, slots, values)
    assert np.array_equal(ans[:, 0], start)
    for w in range(4):
        cur = start[w].copy()
        for t in range(3):
            cur[2 * slots[w, t]:2 * slots[w, t] + 2] = values[w, t]
            assert np.array_equal(ans[w, t + 1], cur)


def test_perfect_report_has_zero_error_and_measures_split():
    start, slots, values = task.make_worlds(KEY, 8, 5)
    ans = task.answers(start, slots, values)
    assert set(task.measures(ans, ans, slots)["measures"].values()) == {0.0}
    wrong = ans.copy()
    wrong[:, 1:] += 0.5                      # every reported number after an edit is off by 0.5
    m = task.measures(wrong, ans, slots)["measures"]
    assert m["post_edit_mse"] == m["addressed_mse"] == m["unrelated_mse"] == 0.25
    assert m["overall_mse"] == 0.25 * 5 / 6


def test_seq_sum_is_plain_left_to_right():
    xs = [1e16, 1.0, -1e16, 1.0]
    assert task.seq_sum(xs) == 1.0           # ((1e16 + 1) - 1e16) + 1
    assert task.fmt(0.1 + 0.2) == "0.30000000000000004"


def test_vector_bytes_are_fixed_and_strict():
    data = npy.encode(np.arange(3, dtype=np.float64))
    assert hashlib.sha256(data).hexdigest() == \
        "8389aa0536b3f51cc9577c0c6bd1992be2b5edd23d56fbc4c04844029b42b205"
    assert np.array_equal(np.load(io.BytesIO(data)), [0.0, 1.0, 2.0])     # NumPy can read it
    assert np.array_equal(npy.decode(data, 3), [0.0, 1.0, 2.0])
    for bad in (data[:-1], data + b"\x00", data.replace(b"<f8", b"<f4"), b""):
        with pytest.raises(ValueError):
            npy.decode(bad, 3)
    with pytest.raises(ValueError):
        npy.decode(data, 4)
    with pytest.raises(ValueError):
        npy.encode(np.array([1.0, float("nan")]))


def _entry(seq=0, asserts=None, beliefs=None, prev=None):
    sk = keys.from_phrase("buto test key")
    root = "sha256:" + "11" * 32
    return receipt.build(record="ab" * 16, root=root, prev=prev or root, seq=seq, kind="claim.make",
                         asserts=asserts or {"e1.metric.child.post_edit_mse": "0.5"},
                         beliefs=beliefs if beliefs is not None else
                         [receipt.equals("e1.metric.child.post_edit_mse", "0.5")],
                         created_at="2026-01-01T00:00:00Z", sk=sk)


def test_entry_passes_the_published_verifier():
    e = _entry()
    report = er1.verify(e)
    assert report["ok"] and report["recomputed_verdict"] == "ALLOW"
    assert e["post_state_root"] == e["pre_state_root"]


def test_wrong_value_is_a_halt_the_published_verifier_agrees_with():
    e = _entry(asserts={"e1.metric.child.post_edit_mse": "0.6"})
    assert e["decision"]["verdict"] == "HALT" and e["decision"]["reason_code"] == "SUPERSEDED_VALUE"
    assert e["decision"]["current"] == "0.5" and e["decision"]["proposed"] == "0.6"
    assert e["post_state_root"] is None
    assert er1.verify(e)["ok"]
    banned = _entry(asserts={"e9.metric.x": "1"}, beliefs=[receipt.excludes("e9.metric.x")])
    assert banned["decision"]["reason_code"] == "BANNED_ENTITY" and er1.verify(banned)["ok"]


def test_any_edit_breaks_the_signature():
    e = _entry()
    e["action"]["asserts"]["e1.metric.child.post_edit_mse"] = "0.4"
    assert not er1.verify(e)["ok"]


def test_record_roundtrip_and_refusals(tmp_path):
    path = str(tmp_path / "rec")
    rec = store.Record.create(path, "ab" * 16)
    with pytest.raises(store.RecordError):
        store.Record.create(path)
    e0 = receipt.build(record=rec.record_id, root=rec.root, prev=rec.root, seq=0, kind="claim.make",
                       asserts={"a": "1"}, beliefs=[], created_at="2026-01-01T00:00:00Z",
                       sk=keys.from_phrase("k"))
    rec.append(e0)
    ref = rec.put_blob(b"hello")
    again = store.Record.open(path)
    assert again.root == rec.root and again.entries == [e0] and again.head() == receipt.entry_hash(e0)
    assert again.get_blob(ref) == b"hello"

    blob_file = os.path.join(path, "blobs", "sha256", ref[7:])
    with open(blob_file, "wb") as fh:
        fh.write(b"jello")
    with pytest.raises(store.RecordError):
        again.get_blob(ref)
    with open(blob_file, "wb") as fh:
        fh.write(b"hello")

    with open(os.path.join(path, "notes.txt"), "w") as fh:
        fh.write("x")
    with pytest.raises(store.RecordError):
        store.Record.open(path)
    os.remove(os.path.join(path, "notes.txt"))

    os.rename(os.path.join(path, "receipts", "000000.json"), os.path.join(path, "receipts", "000001.json"))
    with pytest.raises(store.RecordError):
        store.Record.open(path)
    os.rename(os.path.join(path, "receipts", "000001.json"), os.path.join(path, "receipts", "000000.json"))

    os.symlink(blob_file, os.path.join(path, "blobs", "sha256", "0" * 64))
    with pytest.raises(store.RecordError):
        store.Record.open(path)


def test_zip_is_stable_and_strict(tmp_path):
    path = str(tmp_path / "rec")
    rec = store.Record.create(path, "cd" * 16)
    rec.put_blob(b"payload")
    z1, z2 = str(tmp_path / "a.zip"), str(tmp_path / "b.zip")
    store.export_zip(path, z1)
    store.export_zip(path, z2)
    assert open(z1, "rb").read() == open(z2, "rb").read()
    out = str(tmp_path / "out")
    store.import_zip(z1, out)
    assert store.Record.open(out).root == rec.root
    with pytest.raises(store.RecordError):
        store.import_zip(z1, out)                      # never overwrites

    for bad_name in ("../escape.txt", "receipts/../../x", "RECORD.md", "blobs/sha256/zz", "/abs"):
        bad = str(tmp_path / "bad.zip")
        with zipfile.ZipFile(bad, "w") as zf:
            zf.writestr("manifest.json", open(os.path.join(path, "manifest.json"), "rb").read())
            zf.writestr(bad_name, b"x")
        with pytest.raises(store.RecordError):
            store.import_zip(bad, str(tmp_path / "never"))
        assert not os.path.exists(str(tmp_path / "never"))


def test_keys_stay_outside_and_are_reused(tmp_path, monkeypatch):
    monkeypatch.setenv("BUTO_HOME", str(tmp_path / "home"))
    a = keys.load_or_create("first")
    assert receipt.public_key(a) == receipt.public_key(keys.load_or_create("first"))
    assert receipt.public_key(a) != receipt.public_key(keys.load_or_create("second"))
    mode = os.stat(os.path.join(str(tmp_path / "home"), "keys", "first.key")).st_mode & 0o777
    assert mode == 0o600
    with pytest.raises(ValueError):
        keys.load_or_create("../evil")
