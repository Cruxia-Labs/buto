# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Cruxia
"""Live investigators, tested with recorded replies. No network and no key is used here."""
import http.server
import json
import sys
import threading
import types

import pytest

from buto import minds, store, verify
from test_episode import new_session

START = {"experiment": "quick", "direction": "higher", "rationale": "More of the same may overfit. See episode 1."}


def conclusion_for(state):
    n = state.last().n
    return {"statement": "Child {e%d.metric.child.post_edit_mse}; parent {e%d.metric.parent.post_edit_mse}." % (n, n),
            "direction_observed": state.facts[f"e{n}.result.direction"],
            "prediction_held": state.facts[f"e{n}.result.prediction_held"]}


class Canned:
    """What a fake service answers next, and what it was asked."""
    def __init__(self):
        self.reply, self.asked = "", []


def fake_anthropic(canned):
    mod = types.ModuleType("anthropic")

    class APIError(Exception):
        pass

    class Block:
        def __init__(self, kind, text=""):
            self.type, self.text = kind, text

    class Messages:
        def create(self, **kw):
            canned.asked.append(kw)
            if canned.reply is None:
                raise APIError("down")
            return types.SimpleNamespace(content=[Block("thinking"), Block("text", canned.reply)])

    class Anthropic:
        def __init__(self):
            self.messages = Messages()
    mod.APIError, mod.Anthropic = APIError, Anthropic
    return mod


def fake_openai(canned):
    mod = types.ModuleType("openai")

    class APIError(Exception):
        pass

    class Completions:
        def create(self, **kw):
            canned.asked.append(kw)
            message = types.SimpleNamespace(content=canned.reply)
            return types.SimpleNamespace(choices=[types.SimpleNamespace(message=message)])

    class OpenAI:
        def __init__(self):
            self.chat = types.SimpleNamespace(completions=Completions())
    mod.APIError, mod.OpenAI = APIError, OpenAI
    return mod


@pytest.fixture
def ollama_server(monkeypatch):
    canned = Canned()

    class Handler(http.server.BaseHTTPRequestHandler):
        def _send(self, doc):
            body = json.dumps(doc).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self):
            self._send({"models": [{"name": "tiny:1b"}]})

        def do_POST(self):
            canned.asked.append(json.loads(self.rfile.read(int(self.headers["Content-Length"]))))
            self._send({"message": {"role": "assistant", "content": canned.reply}})

        def log_message(self, *args):
            pass
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    monkeypatch.setenv("OLLAMA_HOST", f"127.0.0.1:{server.server_address[1]}")
    yield canned
    server.shutdown()


def full_episode(tmp_path, mind, canned):
    s = new_session(tmp_path)
    canned.reply = "Here is my answer:\n```json\n" + json.dumps(START) + "\n```"     # fenced, as models do
    entries = s.start(mind)
    assert [e["decision"]["verdict"] for e in entries] == ["ALLOW", "ALLOW"]
    s.run()
    canned.reply = json.dumps(conclusion_for(s.state))
    assert s.conclude(mind)["decision"]["verdict"] == "ALLOW"
    report = verify.verify(store.Record.open(s.record.path))
    assert report.ok, report.problem
    assert report.state.facts["e1.pred.by"] == mind.id and report.state.facts["e1.pred.direction"] == "higher"
    return s


def test_claude_through_the_official_package(tmp_path, monkeypatch):
    canned = Canned()
    monkeypatch.setitem(sys.modules, "anthropic", fake_anthropic(canned))
    mind = minds.get("claude")
    assert mind.id == "claude:claude-opus-5-5"
    s = full_episode(tmp_path, mind, canned)
    first = canned.asked[0]
    assert first["model"] == "claude-opus-5-5" and first["messages"][0]["role"] == "user"
    prompt = first["messages"][0]["content"]
    assert "<<<RECORD" in prompt and "Admitted experiments" in prompt
    assert s.record.get_blob(s.record.entries[0]["action"]["asserts"]["mind.prompt"]).decode() == prompt
    assert minds.get("claude:some-other-model").id == "claude:some-other-model"


def test_openai_through_the_official_package(tmp_path, monkeypatch):
    canned = Canned()
    monkeypatch.setitem(sys.modules, "openai", fake_openai(canned))
    full_episode(tmp_path, minds.get("openai:some-model"), canned)
    with pytest.raises(minds.MindError):
        minds.get("openai")                                   # the model must be named


def test_local_model_through_ollama(tmp_path, ollama_server):
    full_episode(tmp_path, minds.get("ollama:tiny:1b"), ollama_server)
    body = ollama_server.asked[0]
    assert body["model"] == "tiny:1b" and body["stream"] is False and body["think"] is False
    assert body["options"]["temperature"] == 0 and body["format"]["required"] == ["experiment", "direction", "rationale"]


def test_a_bad_reply_is_recorded_as_refused(tmp_path, ollama_server):
    s = new_session(tmp_path)
    ollama_server.reply = "Sure! I would run the gentle experiment because 0.0003 is a good rate."
    entries = s.start(minds.get("ollama:tiny:1b"))
    assert len(entries) == 1 and entries[0]["decision"]["verdict"] == "HALT"
    assert entries[0]["action"]["asserts"]["mind.id"] == "ollama:tiny:1b"
    assert s.record.get_blob(entries[0]["action"]["asserts"]["mind.reply"]) == ollama_server.reply.encode()
    assert verify.verify(store.Record.open(s.record.path)).ok


def test_an_unreachable_mind_records_nothing(tmp_path, monkeypatch, ollama_server):
    s = new_session(tmp_path)
    for spec, setup in (
        ("claude", lambda: monkeypatch.setitem(sys.modules, "anthropic", None)),          # package missing
        ("openai:m", lambda: monkeypatch.setitem(sys.modules, "openai", None)),
        ("ollama:not-pulled", lambda: None),                                               # model missing
        ("ollama:tiny:1b", lambda: setattr(ollama_server, "reply", "")),                   # empty answer
        ("ollama:tiny:1b", lambda: monkeypatch.setenv("OLLAMA_HOST", "127.0.0.1:9")),      # no server
    ):
        setup()
        with pytest.raises(minds.MindError):
            s.start(minds.get(spec))
    canned = Canned()
    canned.reply = None                                                                    # the service fails
    monkeypatch.setitem(sys.modules, "anthropic", fake_anthropic(canned))
    with pytest.raises(minds.MindError):
        s.start(minds.get("claude"))
    assert s.record.entries == []
    with pytest.raises(minds.MindError):
        minds.get("telepathy")


def test_two_minds_continue_one_record(tmp_path, monkeypatch, ollama_server):
    from test_episode import Quick, run_one
    s = new_session(tmp_path)
    run_one(s, Quick())
    canned = Canned()
    monkeypatch.setitem(sys.modules, "anthropic", fake_anthropic(canned))
    canned.reply = json.dumps({**START, "direction": "lower"})
    claude = minds.get("claude")
    s.start(claude)
    s.run()
    canned.reply = json.dumps(conclusion_for(s.state))
    s.conclude(claude)
    report = verify.verify(store.Record.open(s.record.path))
    assert report.ok, report.problem
    assert [ep.mind for ep in report.state.episodes] == ["test/quick", "claude:claude-opus-5-5"]
