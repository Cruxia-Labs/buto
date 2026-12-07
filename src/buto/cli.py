# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Cruxia
"""The command line.

    buto demo                      run one full episode and write ./buto-record
    buto verify [record]           recompute everything; exit 0 = pass, 1 = fail
    buto claim --value X           make a claim about a number; a false one is refused and recorded
    buto tamper [record]           four forgeries of your record, each checked
    buto reopen <zip|folder|specimen>   join as a second operator and test again on new worlds
    buto continue --investigator M run the next episode with another investigator
    buto second-check [record]     the same check by a second program in another language (needs Node)
    buto head [record]             one line that names the record as it is now
    buto show [record]             print what the record says (not a check)
    buto zip [record]              write the record as one .zip file to pass around

Exit codes: 0 pass or done, 1 the record is wrong or a claim was refused, 2 the input
cannot be read, 3 this machine cannot check (its arithmetic does not match the reference).
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time

from . import __version__, episode, experiments, keys, minds, model, rules, store, tamper, view
from . import verify as verifier

DEFAULT = "buto-record"
LIMITS = """Limits, stated plainly:
  - Whoever holds the key can run many episodes and show one. Post the line from
    'buto head' before you look at a result if you want to rule that out.
  - The record proves the order of its entries. It does not prove clock time, who
    signed, which machine ran, or which model answered.
  - er1-verify checks each entry's signature, format and verdict logic. It does not
    check the numbers. 'buto verify' does.
  - The task is small: 2,768 trained numbers. This shows a record, not science at scale."""


def _out(text: str = "") -> None:
    print(text, flush=True)


def _fail(code: int, text: str) -> int:
    print("buto: " + text, file=sys.stderr)
    return code


def _machine_ok() -> bool:
    try:
        return model.self_test()
    except Exception:
        return False


def _open(path: str) -> store.Record:
    return store.Record.open(path)


def _checked(path: str):
    """Open and fully check a record. Returns (record, report)."""
    record = _open(path)
    return record, verifier.verify(record)


def _describe(i: int, entry: dict, facts: dict, seconds: float | None = None) -> str:
    kind, a, verdict = rules.kind_of(entry), entry["action"]["asserts"], entry["decision"]["verdict"]

    def get(suffix: str) -> str:
        return next(v for k, v in a.items() if k.endswith(suffix))
    label = f"  {i:>2}  {kind:<18}"
    if verdict == "HALT":
        d = entry["decision"]
        if d["entity"] == "check.reply":
            return label + f"REFUSED  {a.get('check.reason', '')}"
        if d["reason_code"] == "BANNED_ENTITY":
            return label + f"REFUSED  {d['entity']} is not a recorded fact"
        return label + f"REFUSED  {d['entity']} stated as {d['proposed']}; the record holds {d['current']}"
    if kind == "episode.open":
        return label + f"experiment '{get('.plan.experiment')}': {get('.plan.intervention')}"
    if kind == "prediction.record":
        return label + (f"{get('.pred.by')} predicts the child's error will be {get('.pred.direction').upper()}; "
                        "no training data or test data exists yet")
    if kind == "run.train":
        took = f" in {seconds:.1f} s" if seconds is not None else ""
        return label + (f"child trained{took}; loss {float(get('.loss_first')):.6f} -> {float(get('.loss_last')):.6f}; "
                        "its data and order come from the prediction's hash")
    if kind == "draw.fresh":
        return label + "256 test worlds with 32 edits each, drawn from the prediction's hash"
    if kind == "run.eval":
        return label + f"{a['eval.subject']:<6} error {get('.post_edit_mse')}"
    if kind == "result.deliver":
        held = "HELD" if get(".result.prediction_held") == "yes" else "FAILED"
        return label + (f"child is {get('.result.direction').upper()}; better on "
                        f"{get('.result.worlds_child_better')} of 256 worlds; the prediction {held}")
    if kind == "conclusion.revise":
        return label + f"accepted, by {a['mind.id']}"
    if kind == "claim.make":
        return label + f"accepted, by {a['claim.by']}"
    if kind == "operator.join":
        return label + f"a second key joined as '{a['join.name']}'"
    if kind == "replication.run":
        held = "HELD" if get(".result.prediction_held") == "yes" else "FAILED"
        return label + (f"episode {a[f'r{i}.episode']} on new worlds: child {get('.metric.child.post_edit_mse')} "
                        f"parent {get('.metric.parent.post_edit_mse')} -> {get('.result.direction').upper()}; "
                        f"the prediction {held}")
    return label + verdict


def _run_episode(session: episode.Session, mind, start_at: int, pause: bool = False) -> bool:
    """Start, run and conclude one episode, printing each entry. False if the start was refused.

    An episode that already has its prediction is finished, not started again. With `pause`,
    stop after the prediction, so that the head can be published before any result exists."""
    i = start_at
    last = session.state.last()
    if last is None or last.phase != "predicted":
        for entry in session.start(mind):
            _out(_describe(i, entry, session.state.facts))
            i += 1
        if session.state.last() is None or session.state.last().phase != "predicted":
            return False
        if pause:
            return True
    clock = [time.perf_counter()]

    def step(entry):
        nonlocal i
        now = time.perf_counter()
        _out(_describe(i, entry, session.state.facts, now - clock[0]))
        clock[0], i = now, i + 1
    session.run(step)
    _out(_describe(i, session.conclude(mind), session.state.facts))
    return True


# ---- commands ---------------------------------------------------------------------------

def cmd_demo(args) -> int:
    path = args.dir
    if os.path.exists(path):
        return _fail(2, f"'{path}' already exists. buto never overwrites a record. "
                        f"Move it away, or pass --dir with a new name.")
    if not _machine_ok():
        return _fail(3, "this machine's arithmetic does not match the reference; buto cannot run here.")
    _out(f"buto {__version__}: one research episode, recorded step by step\n")
    record = store.Record.create(path)
    session = episode.Session(record, keys.load_or_create(args.as_name))
    mind = minds.get("scripted")
    _out(f"  question: {experiments.QUESTION}\n")
    _run_episode(session, mind, 0)
    f, n = session.state.facts, session.state.last().n
    wrong = f[f"e{n}.metric.parent.post_edit_mse"]
    planted = session.claim({f"e{n}.metric.child.post_edit_mse": wrong}, "scripted/1 (a careless summary)")
    _out(_describe(len(record.entries) - 1, planted, f))
    _out("      (the careless summary gave the parent's number as the child's; the gate refused it and kept the refusal)")
    zip_path = path.rstrip("/") + ".zip"
    if os.path.exists(zip_path):
        os.remove(zip_path)
    store.export_zip(path, zip_path)
    size = sum(os.path.getsize(os.path.join(d, x)) for d, _s, fs in os.walk(path) for x in fs) // 1024
    name = os.path.basename(path.rstrip("/"))
    arg = "" if name == DEFAULT else " " + name
    _out(f"\nRecord: {name}/ ({len(record.entries)} entries, {size} KB) and {name}.zip")
    _out(f"{view.head_line(record.record_id, record.entries, record.root)}\n")
    _out(LIMITS)
    _out("\nNow try to break it:")
    _out(f"  uvx --offline buto verify{arg}                 recompute every number, retrain the child")
    _out(f"  uvx buto claim{arg} --value {wrong}")
    _out("                                              type that false claim yourself; it is refused")
    _out(f"  uvx buto tamper{arg}                           four forgeries, three of them with valid signatures")
    _out(f"  uvx er1-verify@1.0.1 '{name}/receipts/'*.json   a tool that is not buto checks the entries")
    _out("  uvx buto reopen specimen                    be the second operator on a record from another machine")
    _out(f"  uvx buto head{arg}                             one line to post in public")
    return 0


def cmd_verify(args) -> int:
    if not _machine_ok():
        return _fail(3, "this machine's arithmetic does not match the reference. That is a fact about this "
                        "machine, not about the record. No verdict.")
    try:
        record = _open(args.record)
    except store.RecordError as exc:
        return _fail(2, str(exc))
    if not args.report:
        _out(f"buto verify: {len(record.entries)} entries; recomputing (this retrains every child) ...")
    report = verifier.verify(record)
    if args.report:
        _out(json.dumps({"buto": __version__, "ok": report.ok, "entries": report.entries, "head": report.head,
                         "bad_entry": report.bad_entry, "bad_kind": report.bad_kind,
                         "problem": report.problem, "counts": report.counts}, indent=1, sort_keys=True))
    else:
        _out(verifier.summary(record, report))
    if report.ok and args.head:
        wanted = next((part[5:] for part in args.head.split() if part.startswith("head=")), args.head.strip())
        at = verifier.position_of(record, wanted)
        if at is None:
            _out("FAIL  the record does not contain the head you gave. Entries were cut off its end, "
                 "or this is another record.")
            return 1
        extra = len(record.entries) - 1 - at
        _out("  the head you gave is " + ("the head of this record" if extra == 0 else
                                          f"entry {at}; the record continues it with {extra} more"))
    return 0 if report.ok else 1


def cmd_claim(args) -> int:
    try:
        record = _open(args.record)
        session = episode.Session(record, keys.load_or_create(args.as_name))
    except (store.RecordError, rules.RuleError) as exc:
        return _fail(2, str(exc))
    cited = {}
    for item in args.fact or []:
        name, sep, value = item.partition("=")
        if not sep:
            return _fail(2, "--fact takes NAME=VALUE")
        cited[name] = value
    if args.value is not None:
        n = args.episode or len(session.state.episodes)
        cited[f"e{n}.metric.{args.run}.{args.metric}"] = args.value
    if not cited:
        return _fail(2, "say what you claim: --value X (the child's error), or --fact NAME=VALUE")
    try:
        entry = session.claim(cited, args.by)
    except rules.RuleError as exc:
        return _fail(2, str(exc))
    i = len(record.entries) - 1
    _out(_describe(i, entry, session.state.facts))
    if entry["decision"]["verdict"] == "HALT":
        _out(f"      The claim was refused, and the refusal is now entry {i} of the record. It cannot be withdrawn.")
        return 1
    _out(f"      The claim matches the record. It is now entry {i}.")
    return 0


def _second_checker(path: str):
    """Run the second checker (JavaScript) if Node is on this machine. Returns its last line, or None."""
    node = shutil.which("node")
    script = os.path.join(os.path.dirname(os.path.abspath(__file__)), "checker", "buto_check.mjs")
    if not node or not os.path.exists(script):
        return None
    try:
        res = subprocess.run([node, script, path], capture_output=True, text=True, timeout=600)
    except (OSError, subprocess.TimeoutExpired):
        return None
    lines = [ln for ln in res.stdout.splitlines() if ln.strip()]
    return lines[-1] if lines else f"no output (exit {res.returncode})"


def cmd_second_check(args) -> int:
    script = os.path.join(os.path.dirname(os.path.abspath(__file__)), "checker", "buto_check.mjs")
    node = shutil.which("node")
    if not node:
        _out("The second checker is one JavaScript file with no dependencies. It needs Node 18 or newer,")
        _out("which is not on this machine. With Node installed, run:")
        _out(f"  node {script} {args.record}")
        return 2
    return subprocess.run([node, script, args.record]).returncode


def cmd_tamper(args) -> int:
    if not _machine_ok():
        return _fail(3, "this machine's arithmetic does not match the reference; no verdict.")
    try:
        record = _open(args.record)
        sk = keys.load_or_create(args.as_name)
        _out("buto tamper: checking your untouched record first ...")
        base = verifier.verify(record)
        if not base.ok:
            return _fail(1, f"the record itself does not pass: entry {base.bad_entry}: {base.problem}")
        _out(f"  untouched record            buto verify: PASS ({base.entries} entries)\n")
        workdir = tempfile.mkdtemp(prefix="buto-forgeries-")
        forged = tamper.make(record, sk, workdir)
    except (store.RecordError, tamper.TamperError, rules.RuleError) as exc:
        return _fail(2, str(exc))
    caught = 0
    try:
        for n, (title, what, path) in enumerate(forged, 1):
            good, total = tamper.receipts_accepted(path)
            report = verifier.verify(_open(path), compute=base.compute)
            _out(f"  forgery {n}: {title}")
            _out(f"      {what}")
            _out(f"      er1-verify   {'accepts all ' + str(total) + ' entries' if good == total else f'rejects {total - good} of {total} entries'}")
            if report.ok:
                _out("      buto verify  PASS   <- this forgery was NOT caught. Please report it.")
            else:
                caught += 1
                _out(f"      buto verify  FAIL   entry {report.bad_entry}: {report.problem}")
            second = _second_checker(path)
            if second:
                if second.startswith("PASS"):
                    _out("      2nd checker  PASS, as expected: it does not train again. "
                         "Only buto verify catches this forgery.")
                else:
                    _out(f"      2nd checker  {second}")
            _out()
    finally:
        shutil.rmtree(workdir, ignore_errors=True)
    _out("Signatures prove who wrote a record. Recomputation proves what is true in it.")
    return 0 if caught == len(forged) else 1


def _specimen_zip() -> str:
    folder = os.path.join(os.path.dirname(os.path.abspath(__file__)), "assets")
    names = sorted(n for n in os.listdir(folder) if n.startswith("specimen-") and n.endswith(".zip"))
    if not names:
        raise store.RecordError("this build of buto carries no specimen record")
    import platform
    mine = f"{platform.system()}-{platform.machine()}".lower()
    other = [n for n in names if mine not in n.lower()]
    return os.path.join(folder, (other or names)[0])


def cmd_reopen(args) -> int:
    if not _machine_ok():
        return _fail(3, "this machine's arithmetic does not match the reference; no verdict.")
    source = args.source
    try:
        if source == "specimen":
            source = _specimen_zip()
            dest = args.dir or "buto-specimen"
            _out(f"buto reopen: a record that was made on another machine ({os.path.basename(source)})")
            store.import_zip(source, dest)
        elif os.path.isdir(source):
            dest = source
        else:
            dest = args.dir or os.path.basename(source)[:-4] if source.endswith(".zip") else args.dir
            if not dest:
                return _fail(2, "give a record folder, a record .zip, or the word 'specimen'")
            store.import_zip(source, dest)
        record = _open(dest)
        record.put_blob(experiments.public_parent_bytes())     # a shipped zip may leave the pinned parent out
    except store.RecordError as exc:
        return _fail(2, str(exc))
    _out(f"checking {len(record.entries)} entries before anything is added (this retrains every child) ...")
    report = verifier.verify(record)
    _out(verifier.summary(record, report))
    if not report.ok:
        return 1
    _out()
    _out(view.render(report.state, record.entries, record.get_blob))
    sk = keys.load_or_create(args.as_name)
    session = episode.Session(record, sk, state=report.state, compute=report.compute)
    try:
        if session.signer in report.state.keys and session.signer not in report.state.joins:
            return _fail(2, f"your key '{args.as_name}' wrote this record. A second operator needs another key: "
                            f"add --as second.")
        _out(f"You are now the second operator, with your own key '{args.as_name}'.")
        if session.signer not in report.state.joins:
            _out(_describe(len(record.entries), session.join(args.as_name), session.state.facts))
        todo = [ep.n for ep in session.state.episodes
                if ep.h_deliver and (session.state.joins[session.signer][0], ep.n) not in session.state.replicated]
        if not todo:
            _out("  every delivered episode is already replicated under your key")
        for n in todo:
            i = len(record.entries)
            _out(_describe(i, session.replicate(n), session.state.facts))
        _out("      (the new test worlds come from the hash of YOUR join entry; the first operator could not choose them)")
    except rules.RuleError as exc:
        return _fail(2, str(exc))
    name = os.path.basename(dest.rstrip("/"))
    _out(f"\n{view.head_line(record.record_id, record.entries, record.root)}")
    _out(f"Check the record with your additions:  uvx --offline buto verify {name}")
    return 0


def cmd_continue(args) -> int:
    if not _machine_ok():
        return _fail(3, "this machine's arithmetic does not match the reference; no verdict.")
    try:
        mind = minds.get(args.investigator)
        record = _open(args.record)
    except (store.RecordError, minds.MindError) as exc:
        return _fail(2, str(exc))
    _out(f"checking {len(record.entries)} entries before anything is added ...")
    report = verifier.verify(record)
    if not report.ok:
        _out(verifier.summary(record, report))
        return 1
    session = episode.Session(record, keys.load_or_create(args.as_name), state=report.state, compute=report.compute)
    if session.signer not in report.state.keys:
        return _fail(2, f"your key '{args.as_name}' has not signed this record. Join first: buto reopen "
                        f"{args.record} --as {args.as_name}")
    _out(f"investigator: {mind.id}. It is shown the record and nothing else.\n")
    try:
        last = session.state.last()
        if last is not None and last.phase == "delivered":
            concluded = session.conclude(mind)
            _out(_describe(len(record.entries) - 1, concluded, session.state.facts))
            if concluded["decision"]["verdict"] != "ALLOW":
                _out(f"\n{view.head_line(record.record_id, record.entries, record.root)}")
                _out("The conclusion was refused. The refusal is recorded. Run the command again to ask again.")
                return 1
        ok = _run_episode(session, mind, len(record.entries), pause=args.pause)
    except minds.MindError as exc:
        return _fail(2, f"{exc} Nothing was recorded for this.")
    except rules.RuleError as exc:
        return _fail(2, str(exc))
    _out(f"\n{view.head_line(record.record_id, record.entries, record.root)}")
    if not ok:
        _out("The investigator's reply was refused. The refusal is recorded. Run the command again to ask again.")
        return 1
    if args.pause and session.state.last().phase == "predicted":
        _out("Paused after the prediction. No training data or test data exists yet. Publish the line above,")
        _out("then run the same command without --pause to finish the episode.")
    return 0


def cmd_head(args) -> int:
    try:
        record = _open(args.record)
    except store.RecordError as exc:
        return _fail(2, str(exc))
    _out(view.head_line(record.record_id, record.entries, record.root))
    return 0


def cmd_zip(args) -> int:
    try:
        record = _open(args.record)
        out = args.out or args.record.rstrip("/") + ".zip"
        if os.path.exists(out):
            os.remove(out)
        store.export_zip(args.record, out)
    except store.RecordError as exc:
        return _fail(2, str(exc))
    _out(f"{os.path.basename(out)}: {len(record.entries)} entries, {os.path.getsize(out) // 1024} KB")
    _out(view.head_line(record.record_id, record.entries, record.root))
    return 0


def cmd_show(args) -> int:
    try:
        record = _open(args.record)
        state = episode.replay(record)
    except (store.RecordError, rules.RuleError) as exc:
        return _fail(2, str(exc))
    _out(view.render(state, record.entries, record.get_blob))
    _out("This is what the record says. It is not a check. Run 'buto verify' to recompute it.")
    return 0


def cmd_parent(args) -> int:
    _out(f"{experiments.PUBLIC_PARENT_NAME}  {experiments.PUBLIC_PARENT}")
    if args.rebuild:
        from . import npy
        from .receipt import sha256_ref
        _out("rebuilding from nothing (about 15 seconds) ...")
        got = sha256_ref(npy.encode(experiments.build_public_parent()))
        _out(f"rebuilt              {got}")
        _out("MATCH" if got == experiments.PUBLIC_PARENT else "DIFFERENT")
        return 0 if got == experiments.PUBLIC_PARENT else 1
    return 0


def cmd_selftest(args) -> int:
    ok = _machine_ok()
    _out("arithmetic self-test: " + ("pass" if ok else "FAIL (this machine cannot check records)"))
    return 0 if ok else 3


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="buto", description="A ten-minute open research loop.")
    ap.add_argument("--version", action="version", version=f"buto {__version__}")
    sub = ap.add_subparsers(dest="command", metavar="command")

    def add(name, func, help_text, record=True):
        p = sub.add_parser(name, help=help_text)
        p.set_defaults(func=func)
        if record:
            p.add_argument("record", nargs="?", default=DEFAULT, help="record folder (default: buto-record)")
        return p

    p = add("demo", cmd_demo, "run one full episode and write a record", record=False)
    p.add_argument("--dir", default=DEFAULT, help="where to write the record (default: buto-record)")
    p.add_argument("--as", dest="as_name", default="first", help="name of your key (default: first)")
    p = add("verify", cmd_verify, "recompute everything in a record")
    p.add_argument("--report", action="store_true", help="print a JSON report with no paths or keys in it")
    p.add_argument("--head", help="a head that was published earlier (the hash, or the whole head line); "
                                  "the record must still contain it")
    p = add("claim", cmd_claim, "make a claim about a recorded number")
    p.add_argument("--value", help="the number you claim")
    p.add_argument("--run", default="child", choices=("child", "parent"))
    p.add_argument("--metric", default="post_edit_mse")
    p.add_argument("--episode", type=int)
    p.add_argument("--fact", action="append", metavar="NAME=VALUE", help="claim any recorded fact by name")
    p.add_argument("--by", default="a reader at the keyboard")
    p.add_argument("--as", dest="as_name", default="first")
    p = add("tamper", cmd_tamper, "forge your own record four ways and check each forgery")
    p.add_argument("--as", dest="as_name", default="first")
    p = add("reopen", cmd_reopen, "join a record as a second operator and test it on new worlds", record=False)
    p.add_argument("source", help="a record folder, a record .zip, or the word 'specimen'")
    p.add_argument("--as", dest="as_name", default="second", help="name of your key (default: second)")
    p.add_argument("--dir", help="where to unpack a .zip")
    p = add("continue", cmd_continue, "run the next episode with another investigator")
    p.add_argument("--investigator", default="scripted",
                   help="scripted | claude[:model] | openai[:model] | ollama:<model>")
    p.add_argument("--pause", action="store_true",
                   help="stop after the prediction, so the head can be published before any result exists")
    p.add_argument("--as", dest="as_name", default="first")
    add("second-check", cmd_second_check, "run the second checker (JavaScript; needs Node)")
    add("head", cmd_head, "print one line that names the record as it is now")
    add("show", cmd_show, "print what a record says (not a check)")
    p = add("zip", cmd_zip, "write the record as one .zip file to pass around")
    p.add_argument("-o", "--out", help="the .zip file to write (default: <record>.zip)")
    p = add("parent", cmd_parent, "print the pinned public parent", record=False)
    p.add_argument("--rebuild", action="store_true", help="rebuild it from nothing and compare")
    add("selftest", cmd_selftest, "check this machine's arithmetic", record=False)

    args = ap.parse_args(argv)
    if not getattr(args, "func", None):
        ap.print_help()
        return 2
    try:
        return args.func(args)
    except KeyboardInterrupt:
        return _fail(130, "stopped")


if __name__ == "__main__":
    raise SystemExit(main())
