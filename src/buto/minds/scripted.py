# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Cruxia
"""The built-in investigator. It is a fixed rule, not a model, and it is naive on purpose.

It works through the admitted experiments in a fixed order and always predicts that
the intervention lowers the error. That prediction is sometimes wrong. When it is
wrong, the record says so.
"""
from __future__ import annotations

import json

ORDER = ("repeat", "hot", "gentle", "longer")


class Scripted:
    id = "scripted/1"

    def start(self, prompt: str, state) -> bytes:
        done = {ep.experiment for ep in state.episodes}
        experiment = next((name for name in ORDER if name not in done), ORDER[0])
        return json.dumps({
            "experiment": experiment,
            "direction": "lower",
            "rationale": "This investigator is a fixed rule. It always predicts that the "
                         "intervention lowers the error.",
        }).encode("ascii")

    def conclude(self, prompt: str, state) -> bytes:
        ep = state.last()
        p = f"e{ep.n}."
        observed, held = state.facts[p + "result.direction"], state.facts[p + "result.prediction_held"]
        statement = (
            ("The prediction held. " if held == "yes" else "The prediction failed. ")
            + "On {%splan.test_worlds} fresh worlds with {%splan.test_horizon} edits each, the child's error was "
              "{%smetric.child.post_edit_mse} and the unchanged parent's error was "
              "{%smetric.parent.post_edit_mse}. The child was better on {%sresult.worlds_child_better} "
              "of those worlds. " % (p, p, p, p, p)
            + ("The child becomes the parent of the next episode."
               if observed == "lower" else "The parent stays the parent of the next episode.")
        )
        return json.dumps({"statement": statement, "direction_observed": observed,
                           "prediction_held": held}).encode("ascii")
