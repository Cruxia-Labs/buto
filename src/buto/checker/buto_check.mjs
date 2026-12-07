// SPDX-License-Identifier: Apache-2.0
// Copyright 2026 Cruxia
//
// buto_check.mjs is the second checker for the buto-record/1 format.
// It was written from RECORD_SPEC.md alone. It shares no code with the Python checker.
// It uses the published ER1 verifier (er1_verify.mjs) for the receipt layer:
// signature, binding, state root, verdict, strict JSON and canonical JSON.
// Everything else is done here: the folder, the chain, the kinds, the seeds, the
// worlds, the forward pass, the measures, the texts and the rules.
//
// This checker does not train. For a training entry it takes the child and the loss
// record as the entry names them. It checks the form of both, the fixed part of the
// child against the parent, and the two loss values against the loss record.
//
//   node buto_check.mjs <record-folder>
//   node buto_check.mjs --json <record-folder>
//
// Exit codes: 0 the record passes, 1 it does not pass, 2 it cannot be read.

import { createHash } from "node:crypto";
import { lstatSync, readdirSync, readFileSync, statSync } from "node:fs";
import { join } from "node:path";
import { verify, receiptHash, loadDocument, canonicalJsonForFuzz as canon } from "./er1_verify.mjs";

const FORMAT = "buto-record/1";
const PUBLIC_PARENT = "sha256:14b7bd1e8a501cdb88980f128e589139ec2c8dcd6c946a87dc1e09b32cd60325";
const PUBLIC_PARENT_NAME = "buto-public-parent/1";
const MAX_ENTRY_BYTES = 1024 * 1024;
const MAX_BLOB_BYTES = 8 * 1024 * 1024;
const MAX_REPLY_BYTES = 64 * 1024;
const MODEL_SIZE = 4912;
const FIXED_SIZE = 2144;
const TEST_WORLDS = 256;
const TEST_HORIZON = 32;
const TWO_POW_MINUS_52 = Number.EPSILON; // This is exactly 2^-52.
const NOT_RETRAINED = "training was not run again by this checker; buto verify does that";

// The 16 fields of an entry, in the order of section 3.
const FIELDS = ["schema_version", "receipt_id", "created_at", "chain", "pre_state_root", "post_state_root",
  "action", "action_binding", "beliefs", "decision", "coverage", "operator_version", "key_tier",
  "verification_tier", "witnesses", "signature"];
// The order in which the fields are compared. The most telling fields come first.
const COMPARE = ["chain", "receipt_id", "action", "beliefs", "decision", "schema_version", "coverage", "key_tier",
  "verification_tier", "witnesses", "pre_state_root", "post_state_root", "action_binding", "created_at",
  "operator_version"];
const COVERAGE = {
  certified_modules: [FORMAT],
  exclusions: ["scientific_validity", "operator_identity", "investigator_identity", "machine_identity",
    "wall_clock_time", "record_completeness"],
};
const MEASURES = ["post_edit_mse", "addressed_mse", "unrelated_mse", "overall_mse"];
const QUESTION = "On fresh worlds with 32 edits each, is the child's error lower than the unchanged parent's?";
// Name -> intervention text, steps, rate, edits per training world (section 10).
const EXPERIMENTS = new Map([
  ["repeat", ["Train 4,096 more steps with the same settings.", "4096", "0.001", "2"]],
  ["hot", ["Train 4,096 more steps with a learning rate three times as large.", "4096", "0.003", "2"]],
  ["gentle", ["Train 4,096 more steps with a learning rate one third as large.", "4096", "0.0003", "2"]],
  ["longer", ["Train 4,096 more steps on worlds with 4 edits each.", "4096", "0.001", "4"]],
  ["quick", ["Train 256 more steps with the same settings.", "256", "0.001", "2"]],
]);

// The reasons of section 12. These strings are part of the format.
const R_OBJECT = "the reply is not the requested JSON object";
const R_EXPERIMENT = "the experiment is not on the admitted list";
const R_DIRECTION = "the direction is not 'lower' or 'higher'";
const R_OBSERVED = "direction_observed is not 'lower', 'higher' or 'equal'";
const R_HELD = "prediction_held is not 'yes' or 'no'";
const R_LENGTH = "the text must be 1 to 1200 characters";
const R_ASCII = "the text must be plain printable ASCII";
const R_BRACE = "a brace is used outside a placeholder";
const R_DIGIT = "a digit is typed outside a placeholder";
const R_FACT = "a placeholder names no recorded fact";

const HASH_REF = /^sha256:[0-9a-f]{64}$/;
const FACT_NAME = /^[er][0-9]+\.[a-z0-9_.]+$/;
const LABEL = /^[\x20-\x7e]{1,64}$/;
const PLACEHOLDER = /\{([^{}]*)\}/g;
const POINTER = /(?<![A-Za-z])([Ee]pisode|[Ee]ntry) (0|[1-9][0-9]{0,5})(?![0-9])/g;

// Unreadable: the folder is not a record. Fail: one entry does not pass.
class Unreadable extends Error {}
class Fail extends Error {}
const fail = (why) => { throw new Fail(why); };

// Text that is safe to print on one line. A file name or a stated value must not forge a line.
const plain = (s) => {
  const t = String(s).replace(/[^\x20-\x7e]/g, "?");
  return t.length > 300 ? t.slice(0, 297) + "..." : t;
};
const show = (v) => (v.length > 80 ? v.slice(0, 77) + "..." : v);

// ---- bytes and hashes (sections 1 and 4) ----

function sha256(...parts) {
  const h = createHash("sha256");
  for (const p of parts) h.update(p);
  return h.digest();
}
const ZERO = Buffer.from([0]);
const ascii = (s) => Buffer.from(s, "latin1");
const ref = (bytes) => "sha256:" + sha256(bytes).toString("hex");
const refOfText = (text) => ref(Buffer.from(text, "utf8"));
const refBytes = (hashRef) => Buffer.from(hashRef.slice(7), "hex");
const u32 = (n) => { const b = Buffer.alloc(4); b.writeUInt32BE(n); return b; };
const u64 = (n) => { const b = Buffer.alloc(8); b.writeBigUInt64BE(BigInt(n)); return b; };

// key = SHA-256(domain, 0x00, material).
export const streamKey = (domain, material) => sha256(ascii(domain), ZERO, material);

// ---- worlds (section 6) ----

export function makeWorlds(key, count, horizon) {
  const start = new Float64Array(count * 16);
  const slots = new Uint8Array(count * horizon);
  const values = new Float64Array(count * horizon * 2);
  let j = 0;
  let block = null;
  const word = () => {
    const at = j % 4;
    if (at === 0) block = sha256(ascii("buto/stream/1"), ZERO, key, u64(j / 4));
    j += 1;
    return block.readBigUInt64BE(8 * at);
  };
  const signed = (w) => Number(w >> 11n) * TWO_POW_MINUS_52 - 1;
  for (let w = 0; w < count; w++) {
    for (let c = 0; c < 16; c++) start[w * 16 + c] = signed(word());
    for (let t = 0; t < horizon; t++) {
      const e = w * horizon + t;
      slots[e] = Number(word() % 8n);
      values[2 * e] = signed(word());
      values[2 * e + 1] = signed(word());
    }
  }
  return { count, horizon, start, slots, values };
}

export function worldsDigest(w) {
  const a = Buffer.alloc(w.start.length * 8);
  const b = Buffer.alloc(w.values.length * 8);
  w.start.forEach((x, i) => a.writeDoubleLE(x, i * 8));
  w.values.forEach((x, i) => b.writeDoubleLE(x, i * 8));
  return ref(Buffer.concat([ascii("buto/worlds/1"), ZERO, u32(w.count), u32(w.horizon), a, Buffer.from(w.slots), b]));
}

// ---- stored vectors (section 5) ----

function vectorHead(n) {
  const text = `{'descr': '<f8', 'fortran_order': False, 'shape': (${n},), }`;
  const spaces = (64 - ((10 + text.length + 1) % 64)) % 64;
  const head = Buffer.alloc(10 + text.length + spaces + 1);
  head.write("\x93NUMPY\x01\x00", 0, "latin1");
  head.writeUInt16LE(text.length + spaces + 1, 8);
  head.write(text + " ".repeat(spaces) + "\n", 10, "latin1");
  return head;
}

// Returns the n numbers, or null when the bytes are not exactly a stored vector of n finite numbers.
export function readVector(bytes, n) {
  const head = vectorHead(n);
  if (bytes.length !== head.length + 8 * n || !bytes.subarray(0, head.length).equals(head)) return null;
  const out = new Float64Array(n);
  for (let i = 0; i < n; i++) {
    out[i] = bytes.readDoubleLE(head.length + 8 * i);
    if (!Number.isFinite(out[i])) return null;
  }
  return out;
}

// ---- the model (section 7) ----
// Offsets of the parts in the vector of 4,912 numbers.
const ENC_W1 = 0, ENC_B1 = 512, ENC_W2 = 544, ENC_B2 = 1056;
const RD_W1 = 1072, RD_B1 = 1584, RD_W2 = 1616, RD_B2 = 2128;
const UP_WZ = 2144, UP_A = 2912, UP_B1 = 3296, UP_W2 = 3344, UP_B2 = 4880;

// The products are added left to right, starting from the first product. The bias is added last.
function lin(x, m, w, nIn, nOut, b) {
  const out = new Float64Array(nOut);
  for (let j = 0; j < nOut; j++) {
    let sum = x[0] * m[w + j];
    for (let i = 1; i < nIn; i++) sum = sum + x[i] * m[w + i * nOut + j];
    out[j] = sum + m[b + j];
  }
  return out;
}

function soft(a) {
  for (let j = 0; j < a.length; j++) a[j] = a[j] / (1 + Math.abs(a[j]));
  return a;
}

const encode = (m, world) => lin(soft(lin(world, m, ENC_W1, 16, 32, ENC_B1)), m, ENC_W2, 32, 16, ENC_B2);
const read = (m, state) => lin(soft(lin(state, m, RD_W1, 16, 32, RD_B1)), m, RD_W2, 32, 16, RD_B2);

function edit(m, state, report, s, v0, v1) {
  const diff0 = v0 - report[2 * s];
  const diff1 = v1 - report[2 * s + 1];
  const pre = lin(state, m, UP_WZ, 16, 48, UP_B1);
  for (let j = 0; j < 48; j++) pre[j] = pre[j] + m[UP_A + s * 48 + j];
  const d = lin(soft(pre), m, UP_W2, 48, 32, UP_B2);
  const next = new Float64Array(16);
  for (let k = 0; k < 16; k++) next[k] = (state[k] + d[2 * k] * diff0) + d[2 * k + 1] * diff1;
  return next;
}

// ---- measures (section 8) ----
// Every sum is one running sum in index order: world, then step, then number. It starts from 0.0.
export function evaluate(model, w) {
  const { count, horizon } = w;
  let post = 0.0, addressed = 0.0, unrelated = 0.0, overall = 0.0;
  const perWorld = new Float64Array(count);
  for (let i = 0; i < count; i++) {
    const correct = w.start.slice(i * 16, i * 16 + 16);
    let state = encode(model, correct);
    let report = read(model, state);
    for (let j = 0; j < 16; j++) {
      const diff = report[j] - correct[j];
      overall = overall + diff * diff;
    }
    let own = 0.0;
    for (let t = 0; t < horizon; t++) {
      const e = i * horizon + t;
      const s = w.slots[e], v0 = w.values[2 * e], v1 = w.values[2 * e + 1];
      state = edit(model, state, report, s, v0, v1);
      report = read(model, state);
      correct[2 * s] = v0;
      correct[2 * s + 1] = v1;
      for (let j = 0; j < 16; j++) {
        const diff = report[j] - correct[j];
        const sq = diff * diff;
        post = post + sq;
        overall = overall + sq;
        own = own + sq;
        if (j === 2 * s || j === 2 * s + 1) addressed = addressed + sq;
        else unrelated = unrelated + sq;
      }
    }
    perWorld[i] = own;
  }
  return {
    perWorld,
    post_edit_mse: post / (count * horizon * 16),
    addressed_mse: addressed / (count * horizon * 2),
    unrelated_mse: unrelated / (count * horizon * 14),
    overall_mse: overall / (count * (horizon + 1) * 16),
  };
}

// The shortest decimal string that reads back to the same number, in the form of section 8.
export function measureText(x) {
  if (!Number.isFinite(x)) throw new Error("a measure is not a finite number");
  if (x === 0) return Object.is(x, -0) ? "-0.0" : "0.0";
  const [mantissa, exponent] = Math.abs(x).toExponential().split("e");
  const digits = mantissa.replace(".", "");
  const e = Number(exponent);
  let out;
  if (e >= -4 && e < 16) {
    if (e < 0) out = "0." + "0".repeat(-e - 1) + digits;
    else if (digits.length <= e + 1) out = digits + "0".repeat(e + 1 - digits.length) + ".0";
    else out = digits.slice(0, e + 1) + "." + digits.slice(e + 1);
  } else {
    out = digits[0] + (digits.length > 1 ? "." + digits.slice(1) : "") + "e" + (e < 0 ? "-" : "+")
      + String(Math.abs(e)).padStart(2, "0");
  }
  return (x < 0 ? "-" : "") + out;
}

// The result of a comparison of a child with a parent on the same worlds.
function outcome(parentRun, childRun, predicted) {
  const c = childRun.post_edit_mse, p = parentRun.post_edit_mse;
  const direction = c < p ? "lower" : c > p ? "higher" : "equal";
  let better = 0;
  for (let w = 0; w < childRun.perWorld.length; w++) if (childRun.perWorld[w] < parentRun.perWorld[w]) better += 1;
  return { direction, held: direction === predicted ? "yes" : "no", better: String(better) };
}

// ---- texts and replies (section 12) ----

// Returns null when the text is allowed. Otherwise it returns the reason of the first failed condition.
// `episodes` is the number of episodes opened so far. `entry` is the number of the entry being written.
export function textProblem(text, facts, episodes, entry) {
  const length = [...text].length;
  if (length < 1 || length > 1200) return R_LENGTH;
  if (!/^[\x20-\x7e\n]*$/.test(text)) return R_ASCII;
  const bare = text.replace(PLACEHOLDER, "");
  if (/[{}]/.test(bare)) return R_BRACE;
  // Remove the number of each valid pointer. An invalid pointer stays, so its digits count.
  const rest = bare.replace(POINTER, (all, word, number) => {
    const n = Number(number);
    const valid = word.slice(1) === "pisode" ? n >= 1 && n <= episodes + 1 : n <= entry;
    return valid ? word + " " : all;
  });
  if (/[0-9]/.test(rest)) return R_DIGIT;
  for (const found of text.matchAll(PLACEHOLDER)) if (!facts.has(found[1])) return R_FACT;
  return null;
}

const render = (text, facts) => text.replace(PLACEHOLDER, (all, name) => facts.get(name));

// The JSON object of a reply, or null when the reply is not the requested object.
function readReply(bytes, keys) {
  if (bytes.length > MAX_REPLY_BYTES) return null;
  let doc;
  try {
    // The whole reply must be valid UTF-8. The object is the text from the first { to the last }.
    const text = new TextDecoder("utf-8", { fatal: true, ignoreBOM: true }).decode(bytes);
    const from = text.indexOf("{"), to = text.lastIndexOf("}");
    if (from < 0 || to < from) return null;
    doc = loadDocument(text.slice(from, to + 1));
  } catch {
    return null;
  }
  if (Object.keys(doc).length !== keys.length) return null;
  for (const k of keys) if (!Object.hasOwn(doc, k) || typeof doc[k] !== "string") return null;
  return doc;
}

// ---- the folder (section 2) ----

// The names in a folder with their file status. A symbolic link is refused. .DS_Store is ignored.
function listFolder(dir) {
  const out = [];
  let names;
  try {
    names = readdirSync(dir).sort();
  } catch {
    throw new Unreadable("a folder of the record cannot be listed");
  }
  for (const name of names) {
    const st = lstatSync(join(dir, name));
    if (st.isSymbolicLink()) throw new Unreadable(`a symbolic link is in the record: ${name}`);
    if (name === ".DS_Store" && st.isFile()) continue;
    out.push({ name, st });
  }
  return out;
}

// Reads one file as strict JSON (section 1). Returns the document and its text.
function loadStrict(path, label) {
  try {
    const text = new TextDecoder("utf-8", { fatal: true, ignoreBOM: true }).decode(readFileSync(path));
    return { doc: loadDocument(text), text };
  } catch (e) {
    throw new Unreadable(`${label} cannot be read as strict JSON (${e.message})`);
  }
}

function readRecord(dir) {
  let isFolder = false;
  try { isFolder = statSync(dir).isDirectory(); } catch { isFolder = false; }
  if (!isFolder) throw new Unreadable("the path is not a folder");
  const top = new Map(listFolder(dir).map((x) => [x.name, x.st]));
  for (const [name, st] of top) {
    const fits = name === "manifest.json" ? st.isFile() : (name === "receipts" || name === "blobs") && st.isDirectory();
    if (!fits) throw new Unreadable(`the record holds something that does not belong: ${name}`);
  }
  if (!top.has("manifest.json")) throw new Unreadable("manifest.json is missing");
  if (top.get("manifest.json").size > MAX_ENTRY_BYTES) throw new Unreadable("manifest.json is too large");
  const manifest = loadStrict(join(dir, "manifest.json"), "manifest.json").doc;
  const keys = Object.keys(manifest).sort();
  if (keys.length !== 2 || keys[0] !== "format" || keys[1] !== "record" || manifest.format !== FORMAT
      || typeof manifest.record !== "string" || !/^[0-9a-f]{32}$/.test(manifest.record)) {
    throw new Unreadable("manifest.json is not a buto-record/1 manifest with exactly its two keys");
  }

  const entries = [];
  if (top.has("receipts")) {
    listFolder(join(dir, "receipts")).forEach(({ name, st }, i) => {
      const want = String(i).padStart(6, "0") + ".json";
      if (!st.isFile() || !/^[0-9]{6}\.json$/.test(name)) {
        throw new Unreadable(`something that is not an entry file is among the entries: ${name}`);
      }
      if (name !== want) throw new Unreadable(`the entry files are not numbered from 000000 without gaps: ${want} is missing`);
      if (st.size > MAX_ENTRY_BYTES) throw new Unreadable(`entry file ${name} is larger than 1 MiB`);
      entries.push(loadStrict(join(dir, "receipts", name), `entry file ${name}`));
    });
  }

  // Every blob file must hash to its name, whether an entry uses it or not.
  const blobs = new Map();
  if (top.has("blobs")) {
    const inner = listFolder(join(dir, "blobs"));
    for (const { name, st } of inner) {
      if (name !== "sha256" || !st.isDirectory()) throw new Unreadable(`the record holds something that does not belong: blobs/${name}`);
    }
    for (const { name, st } of inner.length ? listFolder(join(dir, "blobs", "sha256")) : []) {
      if (!st.isFile() || !/^[0-9a-f]{64}$/.test(name)) throw new Unreadable(`something that is not a blob is among the blobs: ${name}`);
      if (st.size > MAX_BLOB_BYTES) throw new Unreadable(`blob ${name} is larger than 8 MiB`);
      let bytes;
      try {
        bytes = readFileSync(join(dir, "blobs", "sha256", name));
      } catch {
        throw new Unreadable(`blob ${name} cannot be read`);
      }
      if (bytes.length > MAX_BLOB_BYTES || sha256(bytes).toString("hex") !== name) {
        throw new Unreadable(`the bytes of a blob do not hash to its name: ${name}`);
      }
      blobs.set(name, bytes);
    }
  }

  // The bytes of a blob, or null when the folder does not hold it.
  const blob = (hashRef) => (blobs.has(hashRef.slice(7)) ? blobs.get(hashRef.slice(7)) : null);
  const root = ref(Buffer.from(canon(manifest), "utf8"));
  return { id: manifest.record, root, entries, blob, models: new Map() };
}

// The numbers of a model blob. The blob must exist and must be a stored vector of 4,912 numbers.
function modelOf(record, hashRef, what) {
  const bytes = record.blob(hashRef);
  if (bytes === null) fail(`${what} is not in the record as a blob`);
  if (!record.models.has(hashRef)) record.models.set(hashRef, readVector(bytes, MODEL_SIZE));
  const model = record.models.get(hashRef);
  if (model === null) fail(`${what} is not a stored vector of 4,912 finite numbers`);
  return model;
}

// ---- the kinds (section 13) ----
// Each kind returns what the entry must state, its rules (name -> value, null means "excludes"),
// and what an accepted entry does to the state. It fails when the kind is not allowed here.

function freeLabel(c, name) {
  const v = c.stated.get(name);
  if (v === undefined) fail(`the entry does not state ${name}`);
  if (!LABEL.test(v)) fail(`${name} is not 1 to 64 printable ASCII characters`);
  return v;
}

function freeBlob(c, name) {
  const v = c.stated.get(name);
  if (v === undefined) fail(`the entry does not state ${name}`);
  if (!HASH_REF.test(v)) fail(`${name} is not a hash reference`);
  const bytes = c.record.blob(v);
  if (bytes === null) fail(`the blob that ${name} names is not in the record`);
  return bytes;
}

function episodeIn(c, phases) {
  const ep = c.state.episodes.at(-1);
  if (!ep) fail("this kind is not allowed here: there is no episode");
  if (!phases.includes(ep.phase)) fail(`this kind is not allowed here: the last episode is in phase ${ep.phase}`);
  return ep;
}

// The three free names of an entry that carries a reply, and the reply itself.
function mindReply(c, keys) {
  const states = new Map([["mind.id", freeLabel(c, "mind.id")]]);
  freeBlob(c, "mind.prompt");
  states.set("mind.prompt", c.stated.get("mind.prompt"));
  const bytes = freeBlob(c, "mind.reply");
  states.set("mind.reply", c.stated.get("mind.reply"));
  return { states, reply: readReply(bytes, keys) };
}

function refused(states, reason) {
  states.set("check.reply", "fail");
  states.set("check.reason", reason);
  return { states, rules: new Map([["check.reply", "pass"]]), apply: null };
}

function episodeOpen(c) {
  const { episodes, facts } = c.state;
  const last = episodes.at(-1);
  if (last && last.phase !== "concluded") fail("an episode is opened before the last episode is concluded");
  const n = episodes.length + 1;
  const { states, reply } = mindReply(c, ["experiment", "direction", "rationale"]);
  const reason = !reply ? R_OBJECT
    : !EXPERIMENTS.has(reply.experiment) ? R_EXPERIMENT
    : reply.direction !== "lower" && reply.direction !== "higher" ? R_DIRECTION
    : textProblem(reply.rationale, facts, episodes.length, c.i);
  if (reason) return refused(states, reason);
  const [intervention, steps, rate, edits] = EXPERIMENTS.get(reply.experiment);
  const fromChild = last && last.observed === "lower";
  const parent = !last ? PUBLIC_PARENT : fromChild ? last.child : last.parent;
  const parentName = !last ? PUBLIC_PARENT_NAME : `e${last.number}.${fromChild ? "child" : "parent"}`;
  // Section 10: when an episode is opened, the record must hold its parent as a blob.
  if (c.record.blob(parent) === null) fail("the record does not hold the parent of this episode as a blob");
  const p = `e${n}.plan.`;
  const must = new Map([
    [p + "question", QUESTION], [p + "intervention", intervention], [p + "metric", "post_edit_mse"],
    [p + "train_updates", steps], [p + "train_lr", rate], [p + "train_horizon", edits],
    [p + "train_worlds", "4096"], [p + "train_batch", "64"], [p + "test_worlds", String(TEST_WORLDS)],
    [p + "test_horizon", String(TEST_HORIZON)], [p + "experiment", reply.experiment],
    [p + "parent", parent], [p + "parent_name", parentName], ["check.reply", "pass"],
  ]);
  for (const [k, v] of must) states.set(k, v);
  const episode = {
    number: n, experiment: reply.experiment, parent, mind: states.get("mind.id"), reply: states.get("mind.reply"),
    direction: reply.direction, rationale: reply.rationale, phase: "open", predicted: null, prediction: null,
    child: null, delivery: null, deliveryEntry: null, observed: null, held: null, worlds: null,
    parentRun: null, childRun: null,
  };
  return { states, rules: must, apply: () => { episodes.push(episode); } };
}

function predictionRecord(c) {
  const ep = episodeIn(c, ["open"]);
  const p = `e${ep.number}.pred.`;
  const must = new Map([[p + "direction", ep.direction], [p + "rationale", refOfText(ep.rationale)], [p + "by", ep.mind]]);
  const apply = (hash) => { ep.phase = "predicted"; ep.predicted = ep.direction; ep.prediction = hash; };
  return { states: new Map(must), rules: must, apply };
}

function runTrain(c) {
  const ep = episodeIn(c, ["predicted"]);
  const p = `e${ep.number}.train.`;
  const states = new Map();
  for (const name of ["runtime.python", "runtime.numpy", "runtime.platform"]) {
    if (c.stated.has(name)) states.set(name, freeLabel(c, name));
  }
  const seed = refBytes(ep.prediction);
  const must = new Map([
    [p + "worlds_key", streamKey("buto/train-worlds/1", seed).toString("hex")],
    [p + "batches_key", streamKey("buto/train-batches/1", seed).toString("hex")],
  ]);
  // Training is not run again. The child and the loss record are taken as the entry names them.
  for (const name of ["child", "losses"]) {
    if (!c.stated.has(p + name)) fail(`the entry does not state ${p + name}`);
    must.set(p + name, c.stated.get(p + name));
  }
  const child = must.get(p + "child"), losses = must.get(p + "losses");
  if (!HASH_REF.test(child)) fail("the child is not named by a hash reference");
  if (!HASH_REF.test(losses)) fail("the loss record is not named by a hash reference");
  // Section 9: the losses at steps 0, 64, 128, ... and at the last step, each step once.
  const steps = Number(EXPERIMENTS.get(ep.experiment)[1]);
  const count = Math.floor((steps - 1) / 64) + 1 + ((steps - 1) % 64 === 0 ? 0 : 1);
  const lossBytes = c.record.blob(losses);
  if (lossBytes === null) fail("the loss record is not in the record as a blob");
  const lossRecord = readVector(lossBytes, count);
  if (lossRecord === null) fail(`the loss record is not a stored vector of ${count} finite numbers`);
  must.set(p + "loss_first", measureText(lossRecord[0]));
  must.set(p + "loss_last", measureText(lossRecord[count - 1]));
  const model = modelOf(c.record, child, "the child");
  const parent = modelOf(c.record, ep.parent, "the parent");
  for (let k = 0; k < FIXED_SIZE; k++) {
    if (!Object.is(model[k], parent[k])) fail("the fixed part of the child is not equal to the fixed part of its parent");
  }
  for (const [k, v] of must) states.set(k, v);
  return { states, rules: must, apply: () => { ep.phase = "trained"; ep.child = child; } };
}

function drawFresh(c) {
  const ep = episodeIn(c, ["trained"]);
  const key = streamKey("buto/fresh-draw/1", refBytes(ep.prediction));
  const worlds = makeWorlds(key, TEST_WORLDS, TEST_HORIZON);
  const p = `e${ep.number}.draw.`;
  const must = new Map([[p + "key", key.toString("hex")], [p + "digest", worldsDigest(worlds)]]);
  return { states: new Map(must), rules: must, apply: () => { ep.phase = "drawn"; ep.worlds = worlds; } };
}

function runEval(c) {
  const ep = episodeIn(c, ["drawn", "eval_parent"]);
  const subject = ep.phase === "drawn" ? "parent" : "child";
  const run = evaluate(modelOf(c.record, ep[subject], `the ${subject}`), ep.worlds);
  c.out.evaluations += 1;
  const must = new Map([["eval.subject", subject]]);
  for (const m of MEASURES) must.set(`e${ep.number}.metric.${subject}.${m}`, measureText(run[m]));
  return { states: new Map(must), rules: must, apply: () => { ep.phase = "eval_" + subject; ep[subject + "Run"] = run; } };
}

function resultDeliver(c) {
  const ep = episodeIn(c, ["eval_child"]);
  const res = outcome(ep.parentRun, ep.childRun, ep.predicted);
  const p = `e${ep.number}.result.`;
  const must = new Map([[p + "direction", res.direction], [p + "prediction_held", res.held],
    [p + "worlds_child_better", res.better], [p + "to", ep.mind]]);
  const apply = (hash) => {
    ep.phase = "delivered"; ep.delivery = hash; ep.deliveryEntry = c.i; ep.observed = res.direction; ep.held = res.held;
  };
  return { states: new Map(must), rules: must, apply };
}

function conclusionRevise(c) {
  const { episodes, facts } = c.state;
  const ep = episodeIn(c, ["delivered", "concluded"]);
  const { states, reply } = mindReply(c, ["statement", "direction_observed", "prediction_held"]);
  const reason = !reply ? R_OBJECT
    : !["lower", "higher", "equal"].includes(reply.direction_observed) ? R_OBSERVED
    : reply.prediction_held !== "yes" && reply.prediction_held !== "no" ? R_HELD
    : textProblem(reply.statement, facts, episodes.length, c.i);
  if (reason) return refused(states, reason);
  const direction = `e${ep.number}.result.direction`, held = `e${ep.number}.result.prediction_held`;
  // The rules hold the values of the record. The entry states the two result values of the reply.
  const rules = new Map();
  for (const found of reply.statement.matchAll(PLACEHOLDER)) rules.set(found[1], facts.get(found[1]));
  rules.set(direction, facts.get(direction));
  rules.set(held, facts.get(held));
  for (const e of episodes) if (e.delivery) rules.set(`cites.e${e.number}`, e.delivery);
  rules.set("concl.statement", refOfText(reply.statement));
  rules.set("concl.rendered", refOfText(render(reply.statement, facts)));
  rules.set("check.reply", "pass");
  for (const [k, v] of rules) states.set(k, v);
  states.set(direction, reply.direction_observed);
  states.set(held, reply.prediction_held);
  return { states, rules, apply: () => { ep.phase = "concluded"; } };
}

function claimMake(c) {
  const states = new Map([["claim.by", freeLabel(c, "claim.by")]]);
  const rules = new Map();
  for (const [name, value] of c.stated) {
    if (name === "claim.by") continue;
    if (!FACT_NAME.test(name)) fail(`a claim states a name that is not shaped like a fact: ${name}`);
    states.set(name, value);
    rules.set(name, c.state.facts.has(name) ? c.state.facts.get(name) : null);
  }
  if (rules.size === 0) fail("a claim cites no fact");
  return { states, rules, apply: null };
}

function operatorJoin(c) {
  if (c.i === 0) fail("an operator cannot join as entry 0");
  if (c.state.keys.has(c.key)) fail("the key that joins has signed this record before");
  const last = c.state.episodes.at(-1);
  if (last && last.phase !== "delivered" && last.phase !== "concluded") fail("an operator joins while an episode is not yet delivered");
  const states = new Map([["join.name", freeLabel(c, "join.name")], ["join.head", c.prev]]);
  const apply = (hash) => { c.state.joins.set(c.key, { entry: c.i, hash }); };
  return { states, rules: new Map([["join.head", c.prev]]), apply };
}

function replicationRun(c) {
  const joined = c.state.joins.get(c.key);
  if (!joined) fail("the key that replicates has no join");
  const r = `r${c.i}.`;
  const k = c.stated.get(r + "episode");
  if (k === undefined) fail(`the entry does not state ${r}episode`);
  const ep = /^[1-9][0-9]{0,5}$/.test(k) ? c.state.episodes.find((e) => String(e.number) === k) : undefined;
  if (!ep || !ep.delivery) fail("the replicated episode has no delivered result");
  // The replication worlds must not be knowable while the episode runs.
  if (joined.entry <= ep.deliveryEntry) fail("the join of this key does not come after the delivery of the replicated episode");
  const mark = `${joined.entry}/${ep.number}`;
  if (c.state.replications.has(mark)) fail("this join has replicated this episode before");
  const key = streamKey("buto/replication-draw/1", Buffer.concat([refBytes(joined.hash), u32(ep.number)]));
  const worlds = makeWorlds(key, TEST_WORLDS, TEST_HORIZON);
  const parentRun = evaluate(modelOf(c.record, ep.parent, "the parent"), worlds);
  const childRun = evaluate(modelOf(c.record, ep.child, "the child"), worlds);
  c.out.evaluations += 2;
  const res = outcome(parentRun, childRun, ep.predicted);
  const must = new Map([[r + "draw.key", key.toString("hex")], [r + "draw.digest", worldsDigest(worlds)],
    [r + "result.direction", res.direction], [r + "result.prediction_held", res.held],
    [r + "result.worlds_child_better", res.better]]);
  for (const m of MEASURES) {
    must.set(`${r}metric.parent.${m}`, measureText(parentRun[m]));
    must.set(`${r}metric.child.${m}`, measureText(childRun[m]));
  }
  const states = new Map(must);
  states.set(r + "episode", k);
  return { states, rules: must, apply: () => { c.state.replications.add(mark); } };
}

const KINDS = new Map([
  ["episode.open", episodeOpen], ["prediction.record", predictionRecord], ["run.train", runTrain],
  ["draw.fresh", drawFresh], ["run.eval", runEval], ["result.deliver", resultDeliver],
  ["conclusion.revise", conclusionRevise], ["claim.make", claimMake], ["operator.join", operatorJoin],
  ["replication.run", replicationRun],
]);

// ---- one entry (section 14) ----

// True when a number in JSON text has a fraction or an exponent. The format allows integers only.
function hasFloat(text) {
  for (let i = 0; i < text.length; i++) {
    const ch = text[i];
    if (ch === '"') {
      i += 1;
      while (i < text.length && text[i] !== '"') i += text[i] === "\\" ? 2 : 1;
    } else if (ch === "." || ch === "E" || (ch === "e" && /[0-9]/.test(text[i - 1]))) {
      return true;
    }
  }
  return false;
}

// Text of the shape YYYY-MM-DDTHH:MM:SSZ. Only the shape is checked, not the calendar.
const TIME_SHAPE = /^[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}Z$/;

function receiptId(root, i) {
  const h = sha256(ascii("buto/receipt-id/1"), ZERO, ascii(root), u64(i)).toString("hex");
  return `${h.slice(0, 8)}-${h.slice(8, 12)}-${h.slice(12, 16)}-${h.slice(16, 20)}-${h.slice(20, 32)}`;
}

// Says in plain words how a field differs from the field that the rules require.
function difference(field, assembled, entry, want, stated) {
  if (field === "chain") {
    const chain = entry.chain !== null && typeof entry.chain === "object" ? entry.chain : {};
    if (chain.sequence_number !== assembled.chain.sequence_number) return "the entry number inside the entry is not the number of its file";
    if (chain.prev_receipt_hash !== assembled.chain.prev_receipt_hash) return "the entry does not name the hash of the entry before it";
    return "the chain field does not name the root of this record";
  }
  if (field === "receipt_id") return "the receipt id is not the id of this record and entry number";
  if (field === "action") {
    for (const [name, value] of want.states) {
      if (!stated.has(name)) return `the entry does not state ${name}`;
      if (stated.get(name) !== value) return `the entry states ${name} as "${show(stated.get(name))}" but the record gives "${show(value)}"`;
    }
    for (const name of stated.keys()) if (!want.states.has(name)) return `the entry states a name that its kind does not allow: ${name}`;
    if (entry.action.resource !== assembled.action.resource) return "the action does not name this record and entry number";
    return "the action holds more than its tool, its stated names and its resource";
  }
  if (field === "beliefs") return "the rules of the entry are not the rules that its kind requires";
  if (field === "decision") return "the decision is not the one that follows from the rules";
  return `the field ${field} is not what the format requires`;
}

// Checks entry i. Returns its hash. Throws Fail when the entry does not pass.
function checkEntry(record, state, i, prev, out) {
  const { doc: entry, text } = record.entries[i];

  // Step 1: the ER1 check.
  const er1 = verify(entry);
  if (!er1.ok) fail(`the ER1 check fails (${er1.errors.length ? er1.errors[0] : "no reason given"})`);

  // Step 2: the fields, the time and the writer.
  if (Object.keys(entry).length !== FIELDS.length || FIELDS.some((f) => !Object.hasOwn(entry, f))) {
    fail("the entry does not have exactly the 16 fields");
  }
  if (hasFloat(text)) fail("a number in the entry is not written as a plain integer");
  if (typeof entry.created_at !== "string" || !TIME_SHAPE.test(entry.created_at)) fail("created_at does not have the shape YYYY-MM-DDTHH:MM:SSZ");
  if (typeof entry.operator_version !== "string" || !/^buto\/[0-9A-Za-z.+-]{1,32}$/.test(entry.operator_version)) {
    fail("operator_version does not name a buto version");
  }
  if (Object.keys(entry.signature).length !== 3) fail("the signature does not have exactly its three fields");

  // Step 3: what the entry must be.
  const key = entry.signature.public_key;
  const tool = entry.action.tool;
  const kind = tool.startsWith("buto/") ? tool.slice(5) : "";
  if (!KINDS.has(kind)) fail(`the kind is not known: ${tool}`);
  if (i !== 0 && kind !== "operator.join" && !state.keys.has(key)) fail("the key that signed this entry is not among the keys of the record");
  const stated = new Map(Object.entries(entry.action.asserts));
  const want = KINDS.get(kind)({ record, state, i, prev, key, stated, out });

  const beliefs = [...want.rules.keys()].sort().map((name) => {
    const value = want.rules.get(name);
    return { belief_id: name, belief_class: "CERTIFIED", entity: name, rule: value === null ? "excludes" : "equals",
      source_kind: "deterministic", status: "active", value: value === null ? "" : value };
  });
  let decision = { verdict: "ALLOW", reason_code: "COHERENT", conflicting_belief_id: null, entity: null, current: null, proposed: null };
  for (const b of beliefs) {
    if (!want.states.has(b.entity)) continue;
    const proposed = want.states.get(b.entity);
    if (b.rule === "excludes") {
      decision = { verdict: "HALT", reason_code: "BANNED_ENTITY", conflicting_belief_id: b.belief_id, entity: b.entity, current: null, proposed };
      break;
    }
    if (proposed !== b.value) {
      decision = { verdict: "HALT", reason_code: "SUPERSEDED_VALUE", conflicting_belief_id: b.belief_id, entity: b.entity, current: b.value, proposed };
      break;
    }
  }
  const asserts = Object.create(null);
  for (const [name, value] of want.states) asserts[name] = value;
  const resource = `${FORMAT}/${record.id}/${i}`;
  const stateRoot = refOfText(canon(beliefs));
  const assembled = {
    schema_version: "action-receipt/v0",
    receipt_id: receiptId(record.root, i),
    created_at: entry.created_at,
    chain: { prev_receipt_hash: prev, chain_root_hash: record.root, sequence_number: i },
    pre_state_root: stateRoot,
    post_state_root: decision.verdict === "ALLOW" ? stateRoot : null,
    action: { tool, asserts, resource },
    action_binding: { tool, args_hash: refOfText(canon({ tool, asserts, resource })), resource },
    beliefs,
    decision,
    coverage: COVERAGE,
    operator_version: entry.operator_version,
    key_tier: "ephemeral",
    verification_tier: "local",
    witnesses: [],
  };
  for (const field of COMPARE) {
    if (canon(assembled[field]) !== canon(entry[field])) fail(difference(field, assembled, entry, want, stated));
  }

  // Step 4: apply the entry. A refused entry changes nothing, but its key counts as seen.
  const hash = receiptHash(entry);
  if (decision.verdict === "ALLOW") {
    if (kind !== "conclusion.revise" && kind !== "claim.make") {
      for (const [name, value] of want.states) if (FACT_NAME.test(name)) state.facts.set(name, value);
    }
    if (want.apply) want.apply(hash);
  }
  state.keys.add(key);
  return hash;
}

// ---- the whole record ----

export function checkRecord(dir) {
  const out = { ok: false, unreadable: false, entries: 0, bad_entry: null, problem: null, head: null, headLine: null, passed: 0, evaluations: 0 };
  let record;
  try {
    record = readRecord(dir);
  } catch (e) {
    out.unreadable = true;
    out.problem = plain(e instanceof Unreadable ? e.message : `the folder cannot be read (${e.message})`);
    return out;
  }
  out.entries = record.entries.length;
  const state = { facts: new Map(), episodes: [], keys: new Set(), joins: new Map(), replications: new Set() };
  let prev = record.root;
  for (let i = 0; i < record.entries.length; i++) {
    try {
      prev = checkEntry(record, state, i, prev, out);
      out.passed = i + 1;
    } catch (e) {
      // Fail closed: an entry that cannot be checked is a failed entry.
      out.bad_entry = i;
      out.problem = plain(e instanceof Fail ? e.message : `the entry could not be checked (${e.message})`);
      return out;
    }
  }
  out.ok = true;
  out.head = prev;
  out.headLine = `${FORMAT} ${record.id} entries=${record.entries.length} head=${prev}`;
  return out;
}

function main(argv) {
  const json = argv.includes("--json");
  const paths = argv.filter((a) => a !== "--json");
  let r;
  if (paths.length !== 1 || paths[0].startsWith("--")) {
    process.stderr.write("usage: node buto_check.mjs [--json] <record-folder>\n");
    r = { ok: false, unreadable: true, entries: 0, bad_entry: null, problem: "wrong usage: name one record folder", head: null, passed: 0, evaluations: 0 };
  } else {
    r = checkRecord(paths[0]);
  }
  if (json) {
    const { ok, unreadable, entries, bad_entry, problem, head } = r;
    process.stdout.write(JSON.stringify({ ok, unreadable, entries, bad_entry, problem, head }) + "\n");
  } else {
    const last = r.ok ? `PASS  ${r.headLine}` : r.unreadable ? `UNREADABLE  ${r.problem}` : `FAIL  entry ${r.bad_entry}: ${r.problem}`;
    process.stdout.write([`entries checked: ${r.passed} of ${r.entries}`, `evaluations recomputed: ${r.evaluations}`, NOT_RETRAINED, last].join("\n") + "\n");
  }
  return r.ok ? 0 : r.unreadable ? 2 : 1;
}

// The check runs when this file is started with node. Another module can import the
// functions without a run when it adds "?lib" to the file name.
if (!import.meta.url.endsWith("?lib")) {
  let code = 2;
  try {
    code = main(process.argv.slice(2));
  } catch (e) {
    process.stdout.write(`UNREADABLE  the checker stopped on an error it did not expect (${plain(e.message)})\n`);
  }
  process.exitCode = code;
}
