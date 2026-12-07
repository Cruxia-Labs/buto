# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Cruxia
"""What each kind of entry must state. The writer and the checker both use this file.

`build` takes the record so far, a kind, and the few free inputs of that kind. It
returns everything the entry must state and every rule the gate applied. The writer
signs that. The checker calls `build` again with the free inputs it reads from the
entry and requires the same result. So a number that buto can compute is never taken
from the entry: it is computed again and compared.

RECORD_SPEC.md section "Kinds" is the rule; this file follows it.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field

import er1_verify as er1

from . import experiments, stream, task
from .receipt import entry_hash, equals, excludes, ref_bytes, sha256_ref

KINDS = ("episode.open", "prediction.record", "run.train", "draw.fresh", "run.eval",
         "result.deliver", "conclusion.revise", "claim.make", "operator.join", "replication.run")
FACT = re.compile(r"^[er][0-9]+\.[a-z0-9_.]+\Z")
_PLACEHOLDER = re.compile(r"\{([^{}]*)\}")
_POINTER = re.compile(r"(?<![A-Za-z])([Ee]pisode|[Ee]ntry) (0|[1-9][0-9]{0,5})(?![0-9])")
_LABEL = re.compile(r"^[ -~]{1,64}\Z")
_REF = re.compile(r"^sha256:[0-9a-f]{64}\Z")
DIRECTIONS = ("lower", "higher")
MAX_TEXT = 1200
MAX_REPLY_BYTES = 64 * 1024
RUNTIME_KEYS = ("runtime.numpy", "runtime.platform", "runtime.python")


class RuleError(Exception):
    """This entry is not allowed at this point of the record."""


@dataclass
class Episode:
    n: int
    experiment: str
    parent: str
    mind: str
    reply: str
    phase: str = "open"
    direction: str | None = None
    h_pred: bytes | None = None
    child: str | None = None
    h_deliver: str | None = None
    deliver_seq: int | None = None
    observed: str | None = None
    held: str | None = None


@dataclass
class State:
    facts: dict = field(default_factory=dict)
    episodes: list = field(default_factory=list)
    keys: list = field(default_factory=list)
    joins: dict = field(default_factory=dict)       # public key -> (entry number, entry hash)
    replicated: set = field(default_factory=set)    # (entry number of the join, episode)
    seq: int = 0
    head: str | None = None

    def last(self) -> Episode | None:
        return self.episodes[-1] if self.episodes else None


@dataclass
class Context:
    compute: object          # compute.Compute
    get_blob: object         # callable: reference -> bytes
    signer: str              # public key of the entry's signer
    prev: str                # hash of the entry before this one (or the record root)
    stated: dict | None = None   # when checking: what the entry states (used only to fail early)


# ---- text and replies -------------------------------------------------------------------

def check_text(text, facts: dict, episodes: int, entry: int):
    """None if the text is allowed, else the reason it is refused.

    A text is plain printable ASCII (and line breaks). It may point at a recorded
    number with a placeholder {name}, and at an existing episode or entry by its
    number ("episode 1", "entry 10"). It contains no other digit. So an investigator
    cannot type a measurement; it can only point at one.

    `episodes` is how many episodes are open so far; `entry` is the number of the
    entry being written."""
    if not isinstance(text, str) or not 1 <= len(text) <= MAX_TEXT:
        return "the text must be 1 to 1200 characters"
    if any(not (" " <= ch <= "~" or ch == "\n") for ch in text):
        return "the text must be plain printable ASCII"
    bare = _PLACEHOLDER.sub("", text)
    if "{" in bare or "}" in bare:
        return "a brace is used outside a placeholder"

    def pointer(m):
        limit = episodes + 1 if m.group(1).lower() == "episode" else entry
        low = 1 if m.group(1).lower() == "episode" else 0
        return m.group(1) if low <= int(m.group(2)) <= limit else m.group(0)
    bare = _POINTER.sub(pointer, bare)
    if any("0" <= ch <= "9" for ch in bare):
        return "a digit is typed outside a placeholder"
    for name in _PLACEHOLDER.findall(text):
        if name not in facts:
            return "a placeholder names no recorded fact"
    return None


def render(text: str, facts: dict) -> str:
    return _PLACEHOLDER.sub(lambda m: facts[m.group(1)], text)


def parse_reply(raw: bytes, names: tuple):
    """The JSON object inside a reply, or None. The object runs from the first { to the last }."""
    if len(raw) > MAX_REPLY_BYTES:
        return None
    try:
        text = raw.decode("utf-8")
        a, b = text.index("{"), text.rindex("}")
        doc = er1.load_document(text[a:b + 1])
    except (ValueError, RecursionError):
        return None
    if not isinstance(doc, dict) or set(doc) != set(names):
        return None
    if not all(isinstance(v, str) for v in doc.values()):
        return None
    return doc


def _refused(base: dict, reason: str):
    asserts = dict(base)
    asserts["check.reply"] = "fail"
    asserts["check.reason"] = reason
    return asserts, [equals("check.reply", "pass")], []


def _mind_inputs(free: dict) -> dict:
    base = {k: free.get(k) for k in ("mind.id", "mind.prompt", "mind.reply")}
    if (not isinstance(base["mind.id"], str) or not _LABEL.match(base["mind.id"])
            or not all(isinstance(base[k], str) and _REF.match(base[k]) for k in ("mind.prompt", "mind.reply"))):
        raise RuleError("an investigator entry needs mind.id, mind.prompt and mind.reply")
    return base


def _beliefs(required: dict) -> list:
    return [equals(k, required[k]) for k in sorted(required)]


# ---- one builder per kind ---------------------------------------------------------------

def _open(state: State, free: dict, ctx: Context):
    last = state.last()
    if last is not None and last.phase != "concluded":
        raise RuleError("the episode before this one has no accepted conclusion yet")
    n = len(state.episodes) + 1
    base = _mind_inputs(free)
    doc = parse_reply(ctx.get_blob(base["mind.reply"]), ("experiment", "direction", "rationale"))
    if doc is None:
        return _refused(base, "the reply is not the requested JSON object")
    if doc["experiment"] not in experiments.EXPERIMENTS:
        return _refused(base, "the experiment is not on the admitted list")
    if doc["direction"] not in DIRECTIONS:
        return _refused(base, "the direction is not 'lower' or 'higher'")
    reason = check_text(doc["rationale"], state.facts, len(state.episodes), state.seq)
    if reason:
        return _refused(base, reason)
    if last is None:
        parent, parent_name = experiments.PUBLIC_PARENT, experiments.PUBLIC_PARENT_NAME
    elif last.observed == "lower":
        parent, parent_name = last.child, f"e{last.n}.child"
    else:
        parent, parent_name = last.parent, f"e{last.n}.parent"
    ctx.get_blob(parent)        # the record must hold its parent
    required = experiments.plan_facts(n, doc["experiment"])
    required[f"e{n}.plan.experiment"] = doc["experiment"]
    required[f"e{n}.plan.parent"] = parent
    required[f"e{n}.plan.parent_name"] = parent_name
    required["check.reply"] = "pass"
    return {**base, **required}, _beliefs(required), []


def _prediction(state: State, free: dict, ctx: Context):
    ep = state.last()
    if ep is None or ep.phase != "open":
        raise RuleError("a prediction needs an open episode with no prediction yet")
    doc = parse_reply(ctx.get_blob(ep.reply), ("experiment", "direction", "rationale"))
    required = {
        f"e{ep.n}.pred.direction": doc["direction"],
        f"e{ep.n}.pred.rationale": sha256_ref(doc["rationale"].encode("ascii")),
        f"e{ep.n}.pred.by": ep.mind,
    }
    return dict(required), _beliefs(required), []


def _train(state: State, free: dict, ctx: Context):
    ep = state.last()
    if ep is None or ep.phase != "predicted":
        raise RuleError("training needs a recorded prediction and no training yet")
    if set(free) - set(RUNTIME_KEYS) or not all(isinstance(v, str) and _LABEL.match(v) for v in free.values()):
        raise RuleError("a training entry may add only runtime.python, runtime.numpy, runtime.platform")
    p = f"e{ep.n}.train."
    if ctx.stated is not None:
        # Checking: compare the cheap seeds before the costly training run.
        for part, domain in (("worlds_key", "buto/train-worlds/1"), ("batches_key", "buto/train-batches/1")):
            want = stream.derive_key(domain, ep.h_pred).hex()
            if ctx.stated.get(p + part) != want:
                raise RuleError("the training data does not derive from the recorded prediction "
                                f"({p + part} is recorded as {ctx.stated.get(p + part)}, recomputes to {want})")
    r = ctx.compute.train(ep.parent, ep.experiment, ep.h_pred)
    required = {p + "worlds_key": r["worlds_key"], p + "batches_key": r["batches_key"],
                p + "child": sha256_ref(r["child"]), p + "losses": sha256_ref(r["losses"]),
                p + "loss_first": r["loss_first"], p + "loss_last": r["loss_last"]}
    return {**free, **required}, _beliefs(required), [r["child"], r["losses"]]


def _draw(state: State, free: dict, ctx: Context):
    ep = state.last()
    if ep is None or ep.phase != "trained":
        raise RuleError("the fresh draw comes after training")
    key = stream.derive_key("buto/fresh-draw/1", ep.h_pred)
    required = {f"e{ep.n}.draw.key": key.hex(), f"e{ep.n}.draw.digest": ctx.compute.worlds(key)["digest"]}
    return dict(required), _beliefs(required), []


def _eval(state: State, free: dict, ctx: Context):
    ep = state.last()
    if ep is None or ep.phase not in ("drawn", "eval_parent"):
        raise RuleError("an evaluation needs the fresh draw; the parent is evaluated first, then the child")
    subject = "parent" if ep.phase == "drawn" else "child"
    key = bytes.fromhex(state.facts[f"e{ep.n}.draw.key"])
    m = ctx.compute.measure(ep.parent if subject == "parent" else ep.child, key)["measures"]
    required = {f"e{ep.n}.metric.{subject}.{name}": task.fmt(m[name]) for name in task.MEASURES}
    required["eval.subject"] = subject
    return dict(required), _beliefs(required), []


def _compare(ctx: Context, parent: str, child: str, key: bytes, predicted: str) -> dict:
    mp, mc = ctx.compute.measure(parent, key), ctx.compute.measure(child, key)
    p, c = mp["measures"][experiments.METRIC], mc["measures"][experiments.METRIC]
    observed = "lower" if c < p else "higher" if c > p else "equal"
    better = sum(1 for a, b in zip(mc["per_world_post_sum"], mp["per_world_post_sum"]) if a < b)
    return {"direction": observed, "prediction_held": "yes" if observed == predicted else "no",
            "worlds_child_better": str(better)}


def _deliver(state: State, free: dict, ctx: Context):
    ep = state.last()
    if ep is None or ep.phase != "eval_child":
        raise RuleError("a result is delivered after both evaluations")
    key = bytes.fromhex(state.facts[f"e{ep.n}.draw.key"])
    required = {f"e{ep.n}.result.{k}": v for k, v in _compare(ctx, ep.parent, ep.child, key, ep.direction).items()}
    required[f"e{ep.n}.result.to"] = ep.mind
    return dict(required), _beliefs(required), []


def _conclusion(state: State, free: dict, ctx: Context):
    ep = state.last()
    if ep is None or ep.phase not in ("delivered", "concluded"):
        raise RuleError("a conclusion needs a delivered result")
    base = _mind_inputs(free)
    doc = parse_reply(ctx.get_blob(base["mind.reply"]), ("statement", "direction_observed", "prediction_held"))
    if doc is None:
        return _refused(base, "the reply is not the requested JSON object")
    if doc["direction_observed"] not in ("lower", "higher", "equal"):
        return _refused(base, "direction_observed is not 'lower', 'higher' or 'equal'")
    if doc["prediction_held"] not in ("yes", "no"):
        return _refused(base, "prediction_held is not 'yes' or 'no'")
    reason = check_text(doc["statement"], state.facts, len(state.episodes), state.seq)
    if reason:
        return _refused(base, reason)
    stated = {f"e{ep.n}.result.direction": doc["direction_observed"],
              f"e{ep.n}.result.prediction_held": doc["prediction_held"]}
    required = {name: state.facts[name] for name in _PLACEHOLDER.findall(doc["statement"])}
    for name in stated:
        required[name] = state.facts[name]
    for other in state.episodes:
        if other.h_deliver:
            required[f"cites.e{other.n}"] = other.h_deliver
    required["concl.statement"] = sha256_ref(doc["statement"].encode("ascii"))
    required["concl.rendered"] = sha256_ref(render(doc["statement"], state.facts).encode("ascii"))
    required["check.reply"] = "pass"
    asserts = {**base, **required, **stated}       # the investigator's own claims are stated last
    return asserts, _beliefs(required), []


def _claim(state: State, free: dict, ctx: Context):
    by = free.get("claim.by")
    cited = {k: v for k, v in free.items() if k != "claim.by"}
    if not isinstance(by, str) or not _LABEL.match(by):
        raise RuleError("a claim needs claim.by: who makes it, in plain ASCII")
    if not cited or not all(FACT.match(k) and isinstance(v, str) for k, v in cited.items()):
        raise RuleError("a claim cites at least one fact by name, and nothing else")
    beliefs = [equals(k, state.facts[k]) if k in state.facts else excludes(k) for k in sorted(cited)]
    return dict(free), beliefs, []


def _join(state: State, free: dict, ctx: Context):
    name = free.get("join.name")
    if set(free) != {"join.name"} or not isinstance(name, str) or not _LABEL.match(name):
        raise RuleError("a join states join.name and nothing else")
    if state.seq == 0:
        raise RuleError("a join cannot be the first entry of a record")
    if ctx.signer in state.keys:
        raise RuleError("a join must be signed by a key that has not signed this record before")
    ep = state.last()
    if ep is not None and ep.phase not in ("delivered", "concluded"):
        raise RuleError("an operator may join only between episodes")
    required = {"join.head": ctx.prev}
    return {**free, **required}, _beliefs(required), []


def _replication(state: State, free: dict, ctx: Context):
    name = f"r{state.seq}.episode"
    if set(free) != {name} or not re.match(r"^[1-9][0-9]{0,5}\Z", str(free[name])):
        raise RuleError(f"a replication states {name} and nothing else")
    k = int(free[name])
    if ctx.signer not in state.joins:
        raise RuleError("only an operator who joined may replicate")
    join_seq, join_hash = state.joins[ctx.signer]
    if k > len(state.episodes) or state.episodes[k - 1].h_deliver is None:
        raise RuleError("that episode has no delivered result to replicate")
    if (join_seq, k) in state.replicated:
        raise RuleError("this operator already replicated that episode")
    ep = state.episodes[k - 1]
    if join_seq < ep.deliver_seq:
        raise RuleError("the operator joined before that result was delivered; its worlds were known too early")
    key = stream.derive_key("buto/replication-draw/1", ref_bytes(join_hash) + k.to_bytes(4, "big"))
    p = f"r{state.seq}."
    required = {p + "draw.key": key.hex(), p + "draw.digest": ctx.compute.worlds(key)["digest"]}
    for subject, ref in (("parent", ep.parent), ("child", ep.child)):
        m = ctx.compute.measure(ref, key)["measures"]
        for measure in task.MEASURES:
            required[f"{p}metric.{subject}.{measure}"] = task.fmt(m[measure])
    for name_, value in _compare(ctx, ep.parent, ep.child, key, ep.direction).items():
        required[p + "result." + name_] = value
    return {**free, **required}, _beliefs(required), []


_BUILDERS = {
    "episode.open": _open, "prediction.record": _prediction, "run.train": _train,
    "draw.fresh": _draw, "run.eval": _eval, "result.deliver": _deliver,
    "conclusion.revise": _conclusion, "claim.make": _claim, "operator.join": _join,
    "replication.run": _replication,
}
# The names of an entry that the checker reads as free inputs. Everything else is recomputed.
_FREE = {
    "episode.open": lambda a: {k: a[k] for k in ("mind.id", "mind.prompt", "mind.reply") if k in a},
    "prediction.record": lambda a: {},
    "run.train": lambda a: {k: v for k, v in a.items() if k.startswith("runtime.")},
    "draw.fresh": lambda a: {},
    "run.eval": lambda a: {},
    "result.deliver": lambda a: {},
    "conclusion.revise": lambda a: {k: a[k] for k in ("mind.id", "mind.prompt", "mind.reply") if k in a},
    "claim.make": lambda a: dict(a),
    "operator.join": lambda a: {k: v for k, v in a.items() if k == "join.name"},
    "replication.run": lambda a: {k: v for k, v in a.items() if re.match(r"^r[0-9]+\.episode\Z", k)},
}


def build(state: State, kind: str, free: dict, ctx: Context):
    """(what the entry states, the rules applied, blobs to store) for one new entry."""
    if kind not in _BUILDERS:
        raise RuleError(f"unknown kind '{kind}'")
    if state.keys and ctx.signer not in state.keys and kind != "operator.join":
        raise RuleError("a new key must join the record before it signs anything else")
    return _BUILDERS[kind](state, free, ctx)


def free_inputs(kind: str, asserts: dict) -> dict:
    if kind not in _FREE:
        raise RuleError(f"unknown kind '{kind}'")
    return _FREE[kind](asserts)


def kind_of(entry: dict) -> str:
    tool = entry.get("action", {}).get("tool", "")
    if not isinstance(tool, str) or not tool.startswith("buto/"):
        raise RuleError("the entry is not a buto entry")
    return tool[5:]


def apply(state: State, entry: dict) -> None:
    """Move the state past one entry. A refused entry is counted but changes nothing else."""
    kind, a = kind_of(entry), entry["action"]["asserts"]
    signer, h = entry["signature"]["public_key"], entry_hash(entry)
    seq = state.seq
    if signer not in state.keys:
        state.keys.append(signer)
    state.seq, state.head = seq + 1, h
    if entry["decision"]["verdict"] != "ALLOW":
        return
    ep = state.last()
    if kind == "episode.open":
        n = len(state.episodes) + 1
        state.episodes.append(Episode(n=n, experiment=a[f"e{n}.plan.experiment"], parent=a[f"e{n}.plan.parent"],
                                      mind=a["mind.id"], reply=a["mind.reply"]))
    elif kind == "prediction.record":
        ep.phase, ep.direction, ep.h_pred = "predicted", a[f"e{ep.n}.pred.direction"], ref_bytes(h)
    elif kind == "run.train":
        ep.phase, ep.child = "trained", a[f"e{ep.n}.train.child"]
    elif kind == "draw.fresh":
        ep.phase = "drawn"
    elif kind == "run.eval":
        ep.phase = "eval_parent" if a["eval.subject"] == "parent" else "eval_child"
    elif kind == "result.deliver":
        ep.phase, ep.h_deliver, ep.deliver_seq = "delivered", h, seq
        ep.observed, ep.held = a[f"e{ep.n}.result.direction"], a[f"e{ep.n}.result.prediction_held"]
    elif kind == "conclusion.revise":
        ep.phase = "concluded"
    elif kind == "operator.join":
        state.joins[signer] = (seq, h)
    elif kind == "replication.run":
        state.replicated.add((state.joins[signer][0], int(a[f"r{seq}.episode"])))
    if kind not in ("conclusion.revise", "claim.make"):
        for name, value in a.items():
            if FACT.match(name):
                state.facts[name] = value
