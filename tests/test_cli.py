# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Cruxia
"""The stranger's path through the command line, in order, with exit codes."""
import json
import os

import pytest

from buto import cli, store


@pytest.fixture(scope="module")
def walk(tmp_path_factory):
    """`buto demo` once; the tests below continue from its record."""
    base = tmp_path_factory.mktemp("walk")
    home = str(base / "home")
    old_home, old_cwd = os.environ.get("BUTO_HOME"), os.getcwd()
    os.environ["BUTO_HOME"] = home
    os.chdir(base)
    assert cli.main(["demo"]) == 0
    yield base, home
    os.chdir(old_cwd)
    if old_home is None:
        os.environ.pop("BUTO_HOME", None)
    else:
        os.environ["BUTO_HOME"] = old_home


@pytest.fixture(autouse=True)
def _in_walk(walk, monkeypatch):
    base, home = walk
    monkeypatch.chdir(base)
    monkeypatch.setenv("BUTO_HOME", home)


def test_demo_wrote_a_full_record_and_refuses_to_overwrite(capsys):
    record = store.Record.open("buto-record")
    kinds = [e["action"]["tool"] for e in record.entries]
    assert kinds == ["buto/episode.open", "buto/prediction.record", "buto/run.train", "buto/draw.fresh",
                     "buto/run.eval", "buto/run.eval", "buto/result.deliver", "buto/conclusion.revise",
                     "buto/claim.make"]
    assert record.entries[8]["decision"]["verdict"] == "HALT"
    assert os.path.exists("buto-record.zip")
    assert cli.main(["demo"]) == 2
    assert "never overwrites" in capsys.readouterr().err


def test_verify_passes_and_reports_without_local_detail(capsys):
    assert cli.main(["verify"]) == 0
    out = capsys.readouterr().out
    assert out.strip().splitlines()[-1].startswith("PASS  buto-record/1 ")
    assert cli.main(["verify", "--report"]) == 0
    report = json.loads(capsys.readouterr().out)
    assert report["ok"] and report["entries"] == 9 and report["counts"]["refused"] == 1
    assert os.getcwd() not in json.dumps(report) and os.path.expanduser("~") not in json.dumps(report)
    assert cli.main(["verify", "no-such-folder"]) == 2


def test_published_head(capsys):
    assert cli.main(["head"]) == 0
    line = capsys.readouterr().out.strip()
    assert cli.main(["verify", "--head", line]) == 0
    assert cli.main(["verify", "--head", "sha256:" + "0" * 64]) == 1


def test_a_false_claim_is_refused_and_a_true_one_is_not(capsys):
    record = store.Record.open("buto-record")
    facts = {k: v for e in record.entries for k, v in e["action"]["asserts"].items()}
    assert cli.main(["claim", "--value", facts["e1.metric.parent.post_edit_mse"]]) == 1
    assert "REFUSED" in capsys.readouterr().out
    assert cli.main(["claim", "--value", record.entries[5]["action"]["asserts"]["e1.metric.child.post_edit_mse"]]) == 0
    assert cli.main(["claim", "--fact", "e1.result.direction=sideways"]) == 1
    assert cli.main(["claim"]) == 2
    assert cli.main(["verify"]) == 0


def test_four_forgeries_are_caught(capsys):
    assert cli.main(["tamper"]) == 0
    out = capsys.readouterr().out
    assert out.count("buto verify  FAIL") == 4
    assert out.count("er1-verify   accepts all") == 3 and "er1-verify   rejects 1 of" in out
    assert "does not derive from the recorded prediction" in out
    assert "the child does not reproduce from its recorded training settings" in out
    if "2nd checker" in out:          # Node is on this machine
        assert out.count("2nd checker  FAIL") == 3
        assert out.count("2nd checker  PASS") == 1 and "it does not train again" in out


def test_second_operator_then_second_episode(capsys):
    assert cli.main(["reopen", "buto-record.zip", "--dir", "elsewhere", "--as", "first"]) == 2     # the writer's own key
    assert cli.main(["reopen", "elsewhere"]) == 0
    out = capsys.readouterr().out
    assert "operator.join" in out and "replication.run" in out
    assert cli.main(["reopen", "elsewhere"]) == 0                                                  # nothing left to replicate
    assert "already replicated" in capsys.readouterr().out
    assert cli.main(["continue", "elsewhere", "--as", "third"]) == 2                              # a key that never joined
    assert cli.main(["continue", "elsewhere", "--as", "second"]) == 0
    assert "experiment 'hot'" in capsys.readouterr().out
    assert cli.main(["verify", "elsewhere"]) == 0
    assert cli.main(["show", "elsewhere"]) == 0
    assert "EPISODE 2" in capsys.readouterr().out


def test_a_damaged_record_fails_with_exit_one(capsys):
    path = os.path.join("elsewhere", "receipts", "000004.json")
    text = open(path).read()
    open(path, "w").write(text.replace('"sequence_number": 4', '"sequence_number": 5'))
    assert cli.main(["verify", "elsewhere"]) == 1
    assert "FAIL" in capsys.readouterr().out
    assert cli.main(["reopen", "elsewhere"]) == 1
    assert cli.main(["continue", "elsewhere", "--as", "second"]) == 1
    open(path, "w").write(text)


def test_small_commands(capsys):
    assert cli.main(["selftest"]) == 0
    assert cli.main(["parent"]) == 0
    assert "sha256:14b7bd1e" in capsys.readouterr().out
    assert cli.main([]) == 2


def test_pause_after_the_prediction_then_finish(capsys):
    assert cli.main(["demo", "--dir", "paused"]) == 0
    assert cli.main(["continue", "paused", "--pause"]) == 0
    record = store.Record.open("paused")
    assert record.entries[-1]["action"]["tool"] == "buto/prediction.record"
    assert cli.main(["head", "paused"]) == 0
    line = capsys.readouterr().out.strip().splitlines()[-1]
    assert cli.main(["continue", "paused"]) == 0
    assert store.Record.open("paused").entries[-1]["action"]["tool"] == "buto/conclusion.revise"
    assert cli.main(["verify", "paused", "--head", line]) == 0
    assert "continues it with 6 more" in capsys.readouterr().out


def test_the_shipped_specimen_is_checked_joined_and_replicated(capsys):
    assert cli.main(["reopen", "specimen"]) == 0
    out = capsys.readouterr().out
    assert "made on another machine" in out and out.count("replication.run") == 2
    assert "the prediction FAILED" in out                 # the specimen holds a failed prediction
    record = store.Record.open("buto-specimen")
    assert len({e["signature"]["public_key"] for e in record.entries}) == 2
    assert cli.main(["verify", "buto-specimen"]) == 0
    assert cli.main(["reopen", "specimen"]) == 2           # never overwrites
