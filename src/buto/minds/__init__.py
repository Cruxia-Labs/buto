# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Cruxia
"""Investigators ("minds"). A mind is asked twice per episode and answers in JSON.

    start(prompt, state)     -> bytes   which admitted experiment to run, and a prediction
    conclude(prompt, state)  -> bytes   a revised conclusion after the result is delivered

A mind never writes to the record. The gate reads its reply, checks it, and writes
the entry. The built-in mind is a fixed rule. A live model is optional; its reply is
checked in the same way and is recorded whether it is accepted or refused.
"""
from __future__ import annotations


class MindError(Exception):
    """The mind could not be reached or did not answer. Nothing is recorded for this."""


def get(spec: str):
    """A mind from its name: scripted | claude[:model] | openai[:model] | ollama:model."""
    name, _, arg = spec.partition(":")
    if name == "scripted" and not arg:
        from . import scripted
        return scripted.Scripted()
    if name in ("claude", "openai", "ollama"):
        from . import live
        return live.make(name, arg)
    raise MindError(f"unknown investigator '{spec}'. Use scripted, claude, openai, or ollama:<model>.")
