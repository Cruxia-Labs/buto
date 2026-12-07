# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Cruxia
"""Episodes: order, predictions that hold and fail, refusals, second operators, lineage."""
import datetime
import json
import os
import zipfile

import pytest

from buto import episode, experiments, keys, minds, rules, store, verify
from buto.minds.scripted import Scripted


class Clock:
    def __init__(self):
        self.t = datetime.datetime(2026, 2, 1, tzinfo=datetime.timezone.utc)

    def __call__(self):
        self.t += datetime.timedelta(seconds=1)
        return self.t.strftime("%Y-%m-%dT%H:%M:%SZ")


class Quick(Scripted):
    """Picks the short admitted experiment, so a test episode takes about a second."""
    id = "test/quick"

    def __init__(self, direction="lower", rationale="A short run. See episode 1."):
        self.direction, self.rationale = direction, rationale

    def start(self, prompt, state):
        return json.dumps({"experiment": "quick", "direction": self.direction,
                           "rationale": self.rationale}).encode("ascii")


def new_session(tmp_path, n=1, phrase="episode test key"):
    record = store.Record.create(str(tmp_path / f"rec{n}"), f"{n:032x}")
    return episode.Session(record, keys.from_phrase(phrase), clock=Clock())


def run_one(session, mind=None):
    mind = mind or Quick()
    session.start(mind)
    session.run()
    return session.conclude(mind)


@pytest.fixture(scope="module")
def both_outcomes(tmp_path_factory):
    """One quick episode whose prediction held and one whose prediction failed."""
    found, base = {}, tmp_path_factory.mktemp("outcomes")
    for n in range(1, 40):
        s = new_session(base, n)
        run_one(s)
        found.setdefault(s.state.last().held, s)
        if len(found) == 2:
            return found
    raise AssertionError("no failing prediction in 39 episodes; the question is not uncertain")


def test_a_prediction_can_fail_and_the_record_still_checks(both_outcomes):
    for held, s in both_outcomes.items():
        report = verify.verify(store.Record.open(s.record.path))
        assert report.ok, report.problem
        f = report.state.facts
        assert f["e1.result.prediction_held"] == held
        assert f["e1.result.direction"] == ("lower" if held == "yes" else "higher")
        child, parent = float(f["e1.metric.child.post_edit_mse"]), float(f["e1.metric.parent.post_edit_mse"])
        assert (child < parent) == (held == "yes")
        assert s.record.entries[7]["decision"]["verdict"] == "ALLOW"      # a failed prediction is concluded too


def test_order_of_an_episode_is_enforced(tmp_path):
    s = new_session(tmp_path)
    for kind in ("prediction.record", "run.train", "draw.fresh", "run.eval", "result.deliver"):
        with pytest.raises(rules.RuleError):
            s.append(kind)
    s.start(Quick())
    for kind in ("draw.fresh", "run.eval", "result.deliver", "prediction.record"):
        with pytest.raises(rules.RuleError):
            s.append(kind)
    with pytest.raises(rules.RuleError):
        s.conclude(Quick())
    with pytest.raises(rules.RuleError):
        s.start(Quick())                       # no second episode before the first is concluded
    s.run()
    with pytest.raises(rules.RuleError):
        s.start(Quick())
    assert s.conclude(Quick())["decision"]["verdict"] == "ALLOW"
    assert len(s.record.entries) == 8


def test_seeds_come_from_the_prediction_hash(both_outcomes):
    s = both_outcomes["yes"]
    from buto import receipt, stream
    h = receipt.ref_bytes(receipt.entry_hash(s.record.entries[1]))
    f = s.state.facts
    assert f["e1.train.worlds_key"] == stream.derive_key("buto/train-worlds/1", h).hex()
    assert f["e1.train.batches_key"] == stream.derive_key("buto/train-batches/1", h).hex()
    assert f["e1.draw.key"] == stream.derive_key("buto/fresh-draw/1", h).hex()
    other = both_outcomes["no"].state.facts
    assert other["e1.draw.key"] != f["e1.draw.key"] and other["e1.train.child"] != f["e1.train.child"]


def test_refused_replies_are_recorded_and_change_nothing(tmp_path):
    s = new_session(tmp_path)
    bad = [
        (b"I think repeat is best.", "the reply is not the requested JSON object"),
        (b'{"experiment": "secret", "direction": "lower", "rationale": "x"}', "the experiment is not on the admitted list"),
        (b'{"experiment": "quick", "direction": "sideways", "rationale": "x"}', "the direction is not 'lower' or 'higher'"),
        (b'{"experiment": "quick", "direction": "lower", "rationale": "about 3 percent"}', "a digit is typed outside a placeholder"),
        (b'{"experiment": "quick", "direction": "lower", "rationale": "see {e1.result.direction}"}', "a placeholder names no recorded fact"),
        (b'{"experiment": "quick", "direction": "lower", "rationale": "x", "extra": "y"}', "the reply is not the requested JSON object"),
        ('{"experiment": "quick", "direction": "lower", "rationale": "café"}'.encode(), "the text must be plain printable ASCII"),
    ]
    for raw, reason in bad:
        class Fixed:
            id = "test/fixed"

            def start(self, prompt, state, raw=raw):
                return raw
        entries = s.start(Fixed())
        assert len(entries) == 1 and entries[0]["decision"]["verdict"] == "HALT"
        assert entries[0]["action"]["asserts"]["check.reason"] == reason
        assert not s.state.episodes and not s.state.facts
    assert verify.verify(store.Record.open(s.record.path)).ok


def test_a_conclusion_that_contradicts_the_result_is_refused(tmp_path):
    s = new_session(tmp_path)
    s.start(Quick())
    s.run()
    f = s.state.facts

    class Wrong:
        id = "test/wrong"

        def __init__(self, **doc):
            self.doc = doc

        def conclude(self, prompt, state):
            return json.dumps(self.doc).encode("ascii")
    truth = {"direction_observed": f["e1.result.direction"], "prediction_held": f["e1.result.prediction_held"]}
    flipped_dir = "higher" if truth["direction_observed"] == "lower" else "lower"
    flipped_held = "no" if truth["prediction_held"] == "yes" else "yes"
    for doc in ({**truth, "statement": "Fine.", "prediction_held": flipped_held},
                {**truth, "statement": "Fine.", "direction_observed": flipped_dir},
                {**truth, "statement": "The error was 0.001."},
                {**truth, "statement": "It was thirty times better {e1.nope}."}):
        entry = s.conclude(Wrong(**doc))
        assert entry["decision"]["verdict"] == "HALT"
        assert s.state.last().phase == "delivered"
    ok = s.conclude(Wrong(**truth, statement="Child {e1.metric.child.post_edit_mse}, see entry 6."))
    assert ok["decision"]["verdict"] == "ALLOW" and s.state.last().phase == "concluded"
    a = ok["action"]["asserts"]
    assert a["e1.metric.child.post_edit_mse"] == f["e1.metric.child.post_edit_mse"]
    assert a["cites.e1"] == s.state.last().h_deliver
    assert verify.verify(store.Record.open(s.record.path)).ok


def test_claims(both_outcomes, tmp_path):
    src = both_outcomes["yes"]
    s = new_session(tmp_path, 7)
    run_one(s)
    f = s.state.facts
    assert s.claim({"e1.metric.child.post_edit_mse": f["e1.metric.child.post_edit_mse"]}, "me")["decision"]["verdict"] == "ALLOW"
    wrong = s.claim({"e1.metric.child.post_edit_mse": f["e1.metric.parent.post_edit_mse"]}, "me")
    assert wrong["decision"]["reason_code"] == "SUPERSEDED_VALUE"
    unknown = s.claim({"e5.metric.child.post_edit_mse": "0.1"}, "me")
    assert unknown["decision"]["reason_code"] == "BANNED_ENTITY"
    for cited in ({}, {"not a fact": "1"}, {"mind.id": "x"}):
        with pytest.raises(rules.RuleError):
            s.claim(cited, "me")
    assert verify.verify(store.Record.open(s.record.path)).ok
    assert src.state.facts["e1.train.child"] != f["e1.train.child"]


def test_second_operator_and_lineage(tmp_path):
    first = new_session(tmp_path)
    run_one(first)
    with pytest.raises(rules.RuleError):
        first.join("me again")                               # the writer cannot join its own record
    with pytest.raises(rules.RuleError):
        first.replicate(1)                                   # only a joined key replicates
    second = episode.Session(first.record, keys.from_phrase("another key"), state=first.state,
                             compute=first.compute, clock=first.clock)
    with pytest.raises(rules.RuleError):
        second.claim({"e1.result.direction": "lower"}, "x")  # a new key must join first
    second.join("second")
    rep = second.replicate(1)
    i = len(first.record.entries) - 1
    a = rep["action"]["asserts"]
    assert a[f"r{i}.draw.key"] != first.state.facts["e1.draw.key"]
    assert a[f"r{i}.metric.parent.post_edit_mse"] != first.state.facts["e1.metric.parent.post_edit_mse"]
    with pytest.raises(rules.RuleError):
        second.replicate(1)                                  # once per join
    with pytest.raises(rules.RuleError):
        second.replicate(2)                                  # no such episode yet
    with pytest.raises(rules.RuleError):
        second.join("twice")

    ep1 = second.state.last()
    concluded = run_one(second)
    ep2 = second.state.last()
    assert ep2.parent == (ep1.child if ep1.observed == "lower" else ep1.parent)
    names = concluded["action"]["asserts"]
    assert names["cites.e1"] == ep1.h_deliver and names["cites.e2"] == ep2.h_deliver   # cites both results
    report = verify.verify(store.Record.open(first.record.path))
    assert report.ok, report.problem
    assert len(report.state.keys) == 2


def test_no_key_and_no_local_detail_in_a_record(tmp_path, monkeypatch):
    home = tmp_path / "private-home-marker"
    monkeypatch.setenv("BUTO_HOME", str(home))
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-test-marker-not-a-real-key")
    record = store.Record.create(str(tmp_path / "rec"))
    sk = keys.load_or_create("first")
    s = episode.Session(record, sk, clock=Clock())
    run_one(s)
    zip_path = str(tmp_path / "rec.zip")
    store.export_zip(record.path, zip_path)
    seed = open(os.path.join(str(home), "keys", "first.key")).read().strip()
    import socket
    needles = [seed.encode(), bytes.fromhex(seed), b"private-home-marker", b"sk-test-marker",
               socket.gethostname().encode(), os.path.expanduser("~").encode()]
    with zipfile.ZipFile(zip_path) as zf:
        for name in zf.namelist():
            data = zf.read(name)
            for needle in needles:
                assert needle not in data, f"{name} holds a local detail"
    assert not [n for n in os.listdir(record.path) if n not in ("manifest.json", "receipts", "blobs")]


def test_scripted_mind_walks_the_admitted_list():
    class S:
        episodes = []
    order = []
    for _ in range(5):
        doc = json.loads(minds.get("scripted").start("", S))
        order.append(doc["experiment"])
        S.episodes = S.episodes + [type("E", (), {"experiment": doc["experiment"]})]
    assert order == ["repeat", "hot", "gentle", "longer", "repeat"]
    assert set(order) <= set(experiments.EXPERIMENTS)
