# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Cruxia
"""Live investigators. Optional, and never trusted.

A live model is shown the prompt (the record, as text) and nothing else. Its reply is
stored as it came, and the gate checks it like any other reply. A reply that breaks a
rule is recorded as refused. A model that cannot be reached, or that returns no text,
raises MindError, and nothing is recorded.

    claude[:model]   needs the `anthropic` package and your own key in ANTHROPIC_API_KEY
    openai:model     needs the `openai` package and your own key in OPENAI_API_KEY
    ollama:model     needs a local Ollama server with the model already pulled

buto itself does not depend on any of these. Add one for a single run with, for example,
`uvx --with anthropic buto continue --investigator claude`.
"""
from __future__ import annotations

import json
import os
import urllib.error
import urllib.request

from . import MindError

CLAUDE_DEFAULT = "claude-opus-5-5"
_START_SCHEMA = {
    "type": "object", "additionalProperties": False, "required": ["experiment", "direction", "rationale"],
    "properties": {"experiment": {"type": "string"}, "direction": {"type": "string", "enum": ["lower", "higher"]},
                   "rationale": {"type": "string"}},
}
_END_SCHEMA = {
    "type": "object", "additionalProperties": False,
    "required": ["statement", "direction_observed", "prediction_held"],
    "properties": {"statement": {"type": "string"},
                   "direction_observed": {"type": "string", "enum": ["lower", "higher", "equal"]},
                   "prediction_held": {"type": "string", "enum": ["yes", "no"]}},
}


class _Live:
    def start(self, prompt: str, state) -> bytes:
        return self._ask(prompt, _START_SCHEMA)

    def conclude(self, prompt: str, state) -> bytes:
        return self._ask(prompt, _END_SCHEMA)

    def _ask(self, prompt: str, schema: dict) -> bytes:
        text = self._call(prompt, schema)
        if not isinstance(text, str) or not text.strip():
            raise MindError(f"{self.id} returned no text.")
        return text.encode("utf-8")


class Claude(_Live):
    def __init__(self, model: str):
        self.model = model or CLAUDE_DEFAULT
        self.id = f"claude:{self.model}"

    def _call(self, prompt: str, schema: dict) -> str:
        try:
            import anthropic
        except ImportError:
            raise MindError("the Claude investigator needs the 'anthropic' package. "
                            "Run: uvx --with anthropic buto continue --investigator claude") from None
        try:
            client = anthropic.Anthropic()
            response = client.messages.create(model=self.model, max_tokens=8000,
                                              messages=[{"role": "user", "content": prompt}])
        except anthropic.APIError as exc:
            raise MindError(f"the Claude API call failed ({type(exc).__name__}).") from None
        except Exception as exc:        # no key, no network
            raise MindError(f"the Claude investigator could not start ({type(exc).__name__}). "
                            "Is ANTHROPIC_API_KEY set?") from None
        return "".join(block.text for block in response.content if block.type == "text")


class OpenAI(_Live):
    def __init__(self, model: str):
        if not model:
            raise MindError("name the model: --investigator openai:<model>")
        self.model = model
        self.id = f"openai:{model}"

    def _call(self, prompt: str, schema: dict) -> str:
        try:
            import openai
        except ImportError:
            raise MindError("the OpenAI investigator needs the 'openai' package. "
                            f"Run: uvx --with openai buto continue --investigator openai:{self.model}") from None
        try:
            client = openai.OpenAI()
            response = client.chat.completions.create(model=self.model,
                                                      messages=[{"role": "user", "content": prompt}])
        except openai.APIError as exc:
            raise MindError(f"the OpenAI API call failed ({type(exc).__name__}).") from None
        except Exception as exc:
            raise MindError(f"the OpenAI investigator could not start ({type(exc).__name__}). "
                            "Is OPENAI_API_KEY set?") from None
        return response.choices[0].message.content or ""


class Ollama(_Live):
    def __init__(self, model: str):
        if not model:
            raise MindError("name the model: --investigator ollama:<model>, for example ollama:qwen3:4b")
        self.model = model
        self.id = f"ollama:{model}"
        host = os.environ.get("OLLAMA_HOST") or "127.0.0.1:11434"
        self.base = host if host.startswith("http") else "http://" + host

    def _post(self, path: str, body: dict | None, timeout: float) -> dict:
        data = None if body is None else json.dumps(body).encode("utf-8")
        request = urllib.request.Request(self.base + path, data=data,
                                         headers={"Content-Type": "application/json"})
        with urllib.request.urlopen(request, timeout=timeout) as response:
            return json.loads(response.read().decode("utf-8"))

    def _call(self, prompt: str, schema: dict) -> str:
        try:
            tags = self._post("/api/tags", None, 5)
        except (urllib.error.URLError, OSError, ValueError):
            raise MindError("no Ollama server answers on this machine. Start Ollama, then try again.") from None
        names = {m.get("name") for m in tags.get("models", [])}
        if self.model not in names and self.model + ":latest" not in names:
            raise MindError(f"Ollama does not have the model '{self.model}'. Pull it first (this can be "
                            f"several GB and is not part of the ten minutes): ollama pull {self.model}")
        context = max(4096, 1024 * (len(prompt) // 3000 + 3))
        body = {"model": self.model, "stream": False, "think": False, "format": schema,
                "messages": [{"role": "user", "content": prompt}],
                "options": {"temperature": 0, "num_ctx": context, "num_predict": 700}}
        try:
            reply = self._post("/api/chat", body, 600)
        except (urllib.error.URLError, OSError, ValueError) as exc:
            raise MindError(f"the Ollama call failed ({type(exc).__name__}).") from None
        return (reply.get("message") or {}).get("content") or ""


def make(name: str, arg: str):
    return {"claude": Claude, "openai": OpenAI, "ollama": Ollama}[name](arg)
