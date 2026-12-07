# buto-record/1: the written rules

This document is the contract. The Python code in `src/buto/` follows it, and the
second checker in `src/buto/checker/buto_check.mjs` was written from it. If the code and
this document disagree, that is a defect; report it.

Words used with exact meanings:

| Word | Meaning |
|---|---|
| **Record** | A folder that holds entries and blobs. |
| **Entry** | One signed step. Each entry names the entry before it. |
| **Blob** | Bytes stored under the name of their own SHA-256. |
| **Fact** | A named value that an accepted entry put into the record. |
| **States** | An entry *states* a name with a value (`action.asserts`). |
| **Rule** | What the gate requires a name to be (`beliefs`). |
| **Refused** | An entry whose verdict is HALT. It is recorded. Its key counts as seen and the chain moves on; nothing else changes. |
| **Recompute** | Do the arithmetic again and compare for exact equality. |
| **Mind** | Whatever plays the investigator: a fixed rule or a language model. |

All numbers are IEEE-754 binary64. All arithmetic is `+ - * /` (and square root in
training), one operation at a time, in the order written here. No operation may be
fused with another, and no sum may be reordered. Under these rules every machine
gets the same bits.

## 1. Bytes, hashes and JSON

- A **hash reference** is the text `sha256:` followed by 64 lowercase hex digits.
- **Canonical JSON** is the ER1 canonical form (er1-spec, CONFORMANCE.md): object keys
  sorted by UTF-16 code unit, no white space, every non-ASCII character escaped as
  `\uXXXX`, integers only (no floats), no normalisation.
- JSON means RFC 8259 JSON: no `NaN`, no `Infinity`, no byte order mark. A JSON
  document with a repeated key at any depth, or with an unpaired surrogate, is refused
  when it is read. "Digit" always means an ASCII digit `0-9`.
- The only number in an entry is `chain.sequence_number`. It is written as a plain
  integer. An entry whose JSON text holds a number with a fraction or an exponent
  (a `.`, an `e` or an `E` in a number) is read, and then fails as an entry. (`-0` is
  read as 0.)

## 2. The folder

```
<record>/manifest.json           {"format":"buto-record/1","record":"<32 lowercase hex>"}
<record>/receipts/NNNNNN.json    entry number NNNNNN (six digits, from 000000, no gaps)
<record>/blobs/sha256/<64 hex>   a blob; its bytes must hash to its name
```

- No other file or folder may be present, and no symbolic link. The only folders are
  `receipts`, `blobs` and `blobs/sha256`; a missing folder counts as empty. A reader
  ignores files named `.DS_Store`.
- Every blob file must hash to its name, whether an entry uses it or not.
- `manifest.json` has exactly the two keys shown.
- The **record root** is `sha256:` + SHA-256 of the canonical JSON of the manifest.
- Limits: an entry file and `manifest.json` are at most 1 MiB each; a blob at most 8 MiB.
- Blob names use lowercase hex digits.
- A record zip holds exactly these files, with these names, and nothing else.

**Unreadable or failed.** A folder that breaks this section is *unreadable* (exit code 2):
a bad manifest; an unexpected file, folder or link; an entry file that is missing from
the sequence, too large, not JSON under section 1, or not a JSON object; a blob that is
too large or does not hash to its name. All of this is settled before the first entry is
checked. Everything else is a *failed entry* (exit code 1), including a blob that an entry
needs and the folder does not hold.

## 3. Entries

An entry is an ER1 v1 receipt (er1-spec) with exactly these 16 top-level fields:

| Field | Value |
|---|---|
| `schema_version` | `"action-receipt/v0"` |
| `receipt_id` | see below |
| `created_at` | Text of the shape `YYYY-MM-DDTHH:MM:SSZ` (digits in place of the letters). Only the shape is checked: not the calendar, not a clock. |
| `chain` | `{"prev_receipt_hash": <hash of the entry before, or the record root for entry 0>, "chain_root_hash": <record root>, "sequence_number": <entry number>}` |
| `pre_state_root` | `sha256:` + SHA-256 of the canonical JSON of `beliefs` |
| `post_state_root` | equal to `pre_state_root` if the verdict is ALLOW; `null` if HALT |
| `action` | `{"tool": "buto/<kind>", "asserts": {name: value, ...}, "resource": "buto-record/1/<record id>/<entry number>"}` |
| `action_binding` | `{"tool": <same>, "args_hash": sha256 of canonical JSON of {"tool","asserts","resource"}, "resource": <same>}` |
| `beliefs` | the rules, in ascending order of `entity` (plain byte order) |
| `decision` | see below |
| `coverage` | `{"certified_modules":["buto-record/1"],"exclusions":["scientific_validity","operator_identity","investigator_identity","machine_identity","wall_clock_time","record_completeness"]}` |
| `operator_version` | `buto/` and then 1 to 32 characters from `0-9 A-Z a-z . + -`, and nothing after |
| `key_tier` | `"ephemeral"` |
| `verification_tier` | `"local"` |
| `witnesses` | `[]` |
| `signature` | `{"algorithm":"ed25519","public_key":<base64url, no padding>,"signature":<base64url, no padding>}`, exactly these three keys |

- Every stated name and value is a string. Names are printable ASCII.
- **Entry hash** = `sha256:` + SHA-256 of the canonical JSON of the entry with
  `signature` set to `null`.
- **Signature** = Ed25519 over the 32 raw bytes of that SHA-256.
- `receipt_id`: let `h` = hex of SHA-256( `"buto/receipt-id/1"` ‖ 0x00 ‖ record root as
  ASCII text (the whole `sha256:...` string) ‖ entry number as 8 bytes big-endian ). The id is `h[0:8]-h[8:12]-h[12:16]-h[16:20]-h[20:32]`.

A **rule** is one of:

```
{"belief_id": N, "belief_class": "CERTIFIED", "entity": N, "rule": "equals",   "source_kind": "deterministic", "status": "active", "value": V}
{"belief_id": N, "belief_class": "CERTIFIED", "entity": N, "rule": "excludes", "source_kind": "deterministic", "status": "active", "value": ""}
```

The **decision** follows from the rules and the stated values (this is the ER1
predicate). Go through the rules in order. Skip a rule whose name is not stated.
The first rule that conflicts decides:

- `excludes` and the name is stated: `{"verdict":"HALT","reason_code":"BANNED_ENTITY","conflicting_belief_id":N,"entity":N,"current":null,"proposed":<stated value>}`
- `equals` and the stated value differs: `{"verdict":"HALT","reason_code":"SUPERSEDED_VALUE","conflicting_belief_id":N,"entity":N,"current":V,"proposed":<stated value>}`
- no conflict: `{"verdict":"ALLOW","reason_code":"COHERENT","conflicting_belief_id":null,"entity":null,"current":null,"proposed":null}`

## 4. The number stream

Everything that looks random comes from SHA-256.

```
key      = SHA-256( domain as ASCII ‖ 0x00 ‖ material )            (32 bytes)
block(i) = SHA-256( "buto/stream/1" ‖ 0x00 ‖ key ‖ i as 8 bytes big-endian )
word(j)  = the unsigned 64-bit big-endian integer at bytes 8*(j mod 4) .. +8 of block(j div 4)
```

- `signed(w) = (w >> 11) * 2^-52 - 1`, a number in [-1, 1). Every step is exact.
- `below(w, n) = w mod n`.

## 5. Vectors

A vector of N numbers is stored as these bytes (a valid NumPy `.npy` file):

```
0x93 "NUMPY" 0x01 0x00
header length L as 2 bytes little-endian
header: {'descr': '<f8', 'fortran_order': False, 'shape': (N,), }  then spaces, then "\n"
        (the least number of spaces that makes 10 + L a multiple of 64)
N numbers, each 8 bytes little-endian
```

A reader accepts only these exact bytes for the N it expects, and only finite numbers.

## 6. Worlds

A world is 16 numbers: 8 slots of 2 numbers. Number `2*s + c` is component `c` of slot `s`.
An edit names a slot and gives it 2 new numbers.

`worlds(key, count, horizon)` reads words from the stream for `key`, in order. For each
world: 16 words → `signed` → the starting numbers; then for each of `horizon` edits:
one word → `below(w, 8)` → the slot, and two words → `signed` → the new numbers.

The **correct answer** after `t` edits is the starting world with the first `t` edits
applied as plain overwrites.

**Worlds digest** = `sha256:` + SHA-256 of: `"buto/worlds/1"` ‖ 0x00 ‖ count (4 bytes
big-endian) ‖ horizon (4 bytes big-endian) ‖ all starting numbers (world by world, 8
bytes little-endian each) ‖ all slots (world by world, edit by edit, one byte each) ‖
all new numbers (world, edit, component; 8 bytes little-endian each).

## 7. The model

A model is one vector of 4,912 numbers, laid out in this order (matrices row by row;
`w[i][j]` connects input `i` to output `j`):

| Part | Shape | Count |
|---|---|---|
| `enc_w1`, `enc_b1` | 16×32, 32 | 544 |
| `enc_w2`, `enc_b2` | 32×16, 16 | 528 |
| `rd_w1`, `rd_b1` | 16×32, 32 | 544 |
| `rd_w2`, `rd_b2` | 32×16, 16 | 528 |
| `up_wz`, `up_a`, `up_b1` | 16×48, 8×48, 48 | 1,200 |
| `up_w2`, `up_b2` | 48×32, 32 | 1,568 |

The first 2,144 numbers (encoder and reader) are **fixed**. The last 2,768 (updater)
are **trained**.

```
lin(x, w, b)[j] = ((x[0]*w[0][j] + x[1]*w[1][j]) + x[2]*w[2][j] + ... ) + b[j]
                  products added left to right, starting from the first product; b[j] last
soft(a)         = a / (1 + |a|)

encode(world)   = lin( soft( lin(world, enc_w1, enc_b1) ), enc_w2, enc_b2 )      16 numbers
read(state)     = lin( soft( lin(state, rd_w1, rd_b1) ), rd_w2, rd_b2 )          16 numbers

edit(state, report, slot s, new numbers v):
    diff0 = v[0] - report[2*s]
    diff1 = v[1] - report[2*s + 1]
    pre[j] = lin(state, up_wz, up_b1)[j] + up_a[s][j]                            48 numbers
    d      = lin( soft(pre), up_w2, up_b2 )                                      32 numbers
    new[k] = (state[k] + d[2*k] * diff0) + d[2*k + 1] * diff1                    16 numbers

rollout(model, world, edits):
    state = encode(start);  report_0 = read(state)
    for t = 1 .. horizon:  state = edit(state, report_(t-1), slot_t, v_t);  report_t = read(state)
```

`report_t` is what the model says the world is after `t` edits.

## 8. Measures

For a model on a set of worlds, let `sq = (report - correct) * (report - correct)` for
every world `w`, step `t` (0 .. horizon) and number `j` (0 .. 15). A sum over a set of
elements adds them in index order (`w`, then `t`, then `j`), left to right, starting from 0.0.

| Measure | Elements | Divided by |
|---|---|---|
| `post_edit_mse` | all `j`, steps `t >= 1` | worlds × horizon × 16 |
| `addressed_mse` | steps `t >= 1`, the two numbers of the slot edited at step `t` | worlds × horizon × 2 |
| `unrelated_mse` | steps `t >= 1`, the other 14 numbers | worlds × horizon × 14 |
| `overall_mse` | all `j`, all steps | worlds × (horizon + 1) × 16 |

The **per-world sum** of world `w` is the sum of `sq` over steps `t >= 1` and all `j`, in
order. "The child is better on world `w`" means its per-world sum is smaller than the parent's.

A measure is written as the **shortest decimal string that reads back to the same
number**, in this form: let the shortest digits be `d1 d2 ... dn` with decimal exponent
`e` (value = `d1.d2...dn × 10^e`). If `-4 <= e < 16`, write it positionally, with `.0`
if there is no fraction (`0.001`, `12.5`, `3.0`). Otherwise write `d1.d2...dn` (or just
`d1`), then `e`, a sign, and at least two exponent digits (`1e-05`, `2.5e+16`). Zero is
written `0.0`. A negative number starts with `-`; negative zero is written `-0.0`. A value
that is not finite has no string; an entry that would need one fails.

## 9. Training

Training is defined by the reference code, `src/buto/model.py`, functions
`updater_grad`, `Adam.step` and `train_updater`. The order of operations in that code
is the rule. In short:

- Training worlds: `worlds(worlds_key, 4096, train_horizon)`.
- Batches: step `u` uses the worlds `below(word(64*u + i), 4096)` for `i = 0..63`,
  words from the stream for `batches_key`.
- Loss: 0.5 × mean squared error on the edited slot + 0.5 × mean squared error on the
  other slots + mean squared distance of the inner state to `encode(correct world)`,
  over all steps after an edit.
- Sums over a batch add neighbours, then neighbours of the results, until one is left.
- Adam with rates 0.9 and 0.999, epsilon 1e-8. Bias corrections use running products,
  never a power function.
- Only the updater changes. A child's first 2,144 numbers must equal its parent's.
- The **loss record** is a stored vector (section 5) of the losses at steps 0, 64, 128, ...
  and at the last step, in that order, each step once. For 4,096 steps that is 65 numbers;
  for 256 steps, 5. `loss_first` and `loss_last` are the measure strings (section 8) of its
  first and last number.

`model.SELF_TEST` pins the result of a small fixed run. A machine that does not
reproduce it cannot check records, and must say so instead of giving a verdict.

## 10. Experiments and the public parent

An episode runs one admitted experiment. Each trains a child from the parent.

| Name | Intervention text | Steps | Rate (as text) | Edits per training world |
|---|---|---|---|---|
| `repeat` | `Train 4,096 more steps with the same settings.` | 4096 | `0.001` | 2 |
| `hot` | `Train 4,096 more steps with a learning rate three times as large.` | 4096 | `0.003` | 2 |
| `gentle` | `Train 4,096 more steps with a learning rate one third as large.` | 4096 | `0.0003` | 2 |
| `longer` | `Train 4,096 more steps on worlds with 4 edits each.` | 4096 | `0.001` | 4 |
| `quick` | `Train 256 more steps with the same settings.` | 256 | `0.001` | 2 |

For episode `n` and experiment `x`, the **plan facts** are:

```
e<n>.plan.question       On fresh worlds with 32 edits each, is the child's error lower than the unchanged parent's?
e<n>.plan.intervention   <intervention text of x>
e<n>.plan.metric         post_edit_mse
e<n>.plan.train_updates  <steps>          e<n>.plan.train_lr       <rate>
e<n>.plan.train_horizon  <edits>          e<n>.plan.train_worlds   4096
e<n>.plan.train_batch    64               e<n>.plan.test_worlds    256
e<n>.plan.test_horizon   32
```

**The public parent** is `buto-public-parent/1`, with hash
`sha256:14b7bd1e8a501cdb88980f128e589139ec2c8dcd6c946a87dc1e09b32cd60325` (the hash of
its stored-vector bytes). Both checkers pin this hash. `experiments.build_public_parent`
rebuilds it from nothing.

When an episode is opened, the record must hold that episode's parent as a blob; if it
does not, the `episode.open` entry fails. This applies to an opening whose reply passes
its checks; a refused opening needs no parent. An empty record needs no blob.

**The parent of an episode**:
- Episode 1: the public parent. `parent_name` is `buto-public-parent/1`.
- Episode `n > 1`: if the result of episode `n-1` was `lower`, the child of episode `n-1`
  (`parent_name` = `e<n-1>.child`); otherwise the parent of episode `n-1`
  (`parent_name` = `e<n-1>.parent`).

## 11. Seeds

Let `H` be the 32 raw bytes of an entry hash.

| Key | Domain | Material |
|---|---|---|
| training worlds | `buto/train-worlds/1` | `H` of the episode's prediction entry |
| training batches | `buto/train-batches/1` | `H` of the episode's prediction entry |
| test worlds | `buto/fresh-draw/1` | `H` of the episode's prediction entry |
| replication worlds | `buto/replication-draw/1` | `H` of the replicating operator's join entry ‖ episode number (4 bytes big-endian) |

So the training data, its order and the test data cannot exist before the prediction
entry does. Test and replication worlds are `worlds(key, 256, 32)`.

## 12. Texts and replies

A mind answers with a **reply**: bytes. The whole reply must be valid UTF-8 and at most
64 KiB. The JSON object in a reply is the text from its first `{` to its last `}`, read as
JSON under section 1. It must be an object with exactly the expected keys, all with
string values. If any of this fails, the reason is `the reply is not the requested JSON object`.

A **text** (a rationale or a statement) is allowed when:
1. it has 1 to 1,200 characters (Unicode code points);
2. every character is printable ASCII (0x20 to 0x7E) or a line feed;
3. after removing every placeholder `{name}` (a `{`, then zero or more characters that
   are not braces, then a `}`), no brace is left;
4. after also removing the number of every valid **pointer**, no digit `0-9` is left.
   Pointers are looked for in the text that remains after step 3.
   A pointer is the word `episode` or `entry` (first letter in either case), one space,
   and a decimal number with no leading zero (`0`, or 1 to 6 digits starting with 1-9),
   where the word is not preceded by a letter and the number is not followed by a digit.
   It is valid if the number is from 1 to (episodes opened before this entry + 1) for
   `episode`, or from 0 to the number of the entry being written for `entry`. An invalid
   pointer is left as it is, so its digits count as typed digits;
5. every placeholder names a fact that the record holds at that point.

So a mind cannot type a measurement. It can only point at one, or at an episode or an
entry. **Rendering** a text replaces each placeholder with the fact's value, in one pass.

The first failed condition gives the **reason**, one of these exact strings:

```
the reply is not the requested JSON object
the experiment is not on the admitted list
the direction is not 'lower' or 'higher'
direction_observed is not 'lower', 'higher' or 'equal'
prediction_held is not 'yes' or 'no'
the text must be 1 to 1200 characters
the text must be plain printable ASCII
a brace is used outside a placeholder
a digit is typed outside a placeholder
a placeholder names no recorded fact
```

Conditions are checked in the order given in section 13 for each kind; text conditions in
the order 1 to 5 above. (Reasons: 1 → `the text must be 1 to 1200 characters`, 2 → `the
text must be plain printable ASCII`, 3 → `a brace is used outside a placeholder`, 4 → `a
digit is typed outside a placeholder`, 5 → `a placeholder names no recorded fact`.)

## 13. Kinds

**State.** A checker keeps, while it walks the entries:
- the **facts**: name → value;
- the **episodes**, each with: number, experiment, parent (hash), mind, reply (hash),
  phase, predicted direction, prediction hash, child (hash), delivery hash, observed
  direction, held;
- the **keys** that have signed, in order of first use;
- the **joins**: key → (entry number, entry hash) of that key's join;
- the **replications**: set of (entry number of the join, episode number).

Phases of an episode: `open` → `predicted` → `trained` → `drawn` → `eval_parent` →
`eval_child` → `delivered` → `concluded`.

**For every entry**: its key must already be among the keys, unless the entry is entry 0
or an `operator.join`. A key joins at most once.

**Which entries can be refused.** Only three: an `episode.open` or a `conclusion.revise`
whose reply fails a check, a `conclusion.revise` that contradicts the delivered result,
and a `claim.make`. For these, the "When" condition still applies. Any other entry with
the verdict HALT fails the record, and so does any entry whose "When" is not met.

**After an accepted entry (ALLOW)** the state changes as its kind says. A fact is every
stated name of the form `^[er][0-9]+\.[a-z0-9_.]+$` in an accepted entry of any kind
except `conclusion.revise` and `claim.make`. **A refused entry (HALT) changes nothing**
except that its key counts as seen and the chain moves on.

For each kind: *when* it is allowed, its *free* names (taken from the entry as they
are), and what it *must state*. `rules` = one `equals` rule for every name listed under
"must state" unless said otherwise, in ascending name order. An entry states exactly
its free names and its "must state" names, and nothing else.

### `episode.open`
- When: there is no episode, or the last episode is `concluded`. Let `n` = number of episodes + 1.
- Free: `mind.id` (1 to 64 printable ASCII characters), `mind.prompt`, `mind.reply` (hash
  references; both blobs must exist).
- Reply keys: `experiment`, `direction`, `rationale`. Checked in this order: is the
  requested object; `experiment` is admitted; `direction` is `lower` or `higher`;
  `rationale` is an allowed text.
- If a check fails, the entry states only the three free names plus `check.reply` = `fail`
  and `check.reason` = the reason; its only rule is `check.reply equals pass`. So it is refused.
- Otherwise it must state: the plan facts of `n` and the experiment; `e<n>.plan.experiment`;
  `e<n>.plan.parent` (hash) and `e<n>.plan.parent_name` (section 10); `check.reply` = `pass`.
- Effect: a new episode in phase `open`.

### `prediction.record`
- When: the last episode is `open`.
- Free: none.
- Must state, from the reply of the episode's `episode.open` entry:
  `e<n>.pred.direction`; `e<n>.pred.rationale` = hash reference of the rationale's bytes;
  `e<n>.pred.by` = the episode's `mind.id`.
- Effect: phase `predicted`; the prediction hash is this entry's hash.

### `run.train`
- When: phase `predicted`.
- Free: any of `runtime.python`, `runtime.numpy`, `runtime.platform` (1 to 64 printable ASCII).
- Must state: `e<n>.train.worlds_key`, `e<n>.train.batches_key` (64 hex digits, section 11);
  `e<n>.train.child` = hash of the child's stored-vector bytes; `e<n>.train.losses` = hash of
  the stored loss record; `e<n>.train.loss_first`, `e<n>.train.loss_last` (measure strings).
  The child and loss-record blobs must exist.
- Effect: phase `trained`; the episode's child.

### `draw.fresh`
- When: phase `trained`.
- Must state: `e<n>.draw.key` (64 hex digits), `e<n>.draw.digest` (worlds digest).
- Effect: phase `drawn`.

### `run.eval`
- When: phase `drawn` (the subject is `parent`) or `eval_parent` (the subject is `child`).
- Must state: `eval.subject`; `e<n>.metric.<subject>.<measure>` for the four measures of
  that model on the test worlds.
- Effect: phase `eval_parent` or `eval_child`.

### `result.deliver`
- When: phase `eval_child`.
- Must state: `e<n>.result.direction` = `lower`, `higher` or `equal` (the child's
  `post_edit_mse` compared with the parent's, as numbers);
  `e<n>.result.prediction_held` = `yes` if that equals the predicted direction, else `no`;
  `e<n>.result.worlds_child_better` = count of worlds where the child is better;
  `e<n>.result.to` = the episode's `mind.id`.
- Effect: phase `delivered`; the delivery hash is this entry's hash.

### `conclusion.revise`
- When: phase `delivered` or `concluded`.
- Free: `mind.id`, `mind.prompt`, `mind.reply`.
- Reply keys: `statement`, `direction_observed`, `prediction_held`. Checked in this order:
  is the requested object; `direction_observed` is `lower`, `higher` or `equal`;
  `prediction_held` is `yes` or `no`; `statement` is an allowed text.
- If a check fails: as for `episode.open`.
- Otherwise the entry states the free names and these names. The **rules** are one
  `equals` rule for each of them, with the value the *record* holds:
  - every fact named by a placeholder of the statement (value = the fact);
  - `e<n>.result.direction` and `e<n>.result.prediction_held` (value = the fact);
  - `cites.e<k>` = the delivery hash, for every episode `k` that has one;
  - `concl.statement` = hash reference of the statement's bytes;
  - `concl.rendered` = hash reference of the rendered statement's bytes;
  - `check.reply` = `pass`.

  The entry **states** the same values, except that `e<n>.result.direction` and
  `e<n>.result.prediction_held` are stated with the values from the reply. So a
  conclusion that contradicts the delivered result is refused.
- Effect (if accepted): phase `concluded`.

### `claim.make`
- When: any time.
- Free: `claim.by` (1 to 64 printable ASCII) and one or more fact-shaped names with any
  string values.
- Rules: for each cited name in ascending order: `equals` the fact's value if the record
  holds that fact, else `excludes`.
- Effect: none.

### `operator.join`
- When: the entry is not entry 0; the key has not signed this record before; and there is
  no episode, or the last episode is `delivered` or `concluded`.
- Free: `join.name` (1 to 64 printable ASCII).
- Must state: `join.head` = the hash of the entry before this one.
- Effect: the join of this key.

### `replication.run`
- When: the key has a join; the entry's free name is `r<i>.episode` = `k` (`i` = this
  entry's number; `k` = 1 to 6 digits with no leading zero); episode `k` has a delivery
  hash; the join entry comes after the delivery entry of episode `k` (so the replication
  worlds could not be known while that episode ran); this join has not replicated
  episode `k` before.
- Must state (prefix `r<i>.`): `draw.key`, `draw.digest` for the replication worlds;
  `metric.parent.<measure>` and `metric.child.<measure>` for the four measures of
  episode `k`'s parent and child on those worlds; `result.direction`,
  `result.prediction_held` (against episode `k`'s predicted direction),
  `result.worlds_child_better`.
- Effect: the replication is noted; the facts are added.

## 14. What a checker does

For entry `i` = 0, 1, 2, ... in order, with `prev` = the hash of entry `i-1` (or the record root):

1. The entry must pass the ER1 check (signature, binding, state root, verdict follows
   from its rules, `post_state_root`).
2. It must have exactly the 16 fields, a well-formed `created_at` and `operator_version`.
3. Compute what an entry of its kind must state and which rules apply, from the state,
   the free names read from the entry, and section 13. Assemble the entry of section 3
   from that. It must equal the entry in every field except `signature` (same JSON
   value: same canonical JSON).
4. Apply the entry to the state.

The first entry that fails ends the check. The record is then not valid from that entry on.

A check proves that the record is a valid chain **up to its last entry**. It cannot see
entries that were cut off the end. To detect that, compare the head line with one that
was published earlier (`buto verify --head`).

## 15. The head line

```
buto-record/1 <record id> entries=<count> head=<hash of the last entry, or the record root>
```

## 16. Exit codes

| Code | Meaning |
|---|---|
| 0 | The record passes. |
| 1 | The record does not pass. |
| 2 | The input cannot be read as a record, or the command was used wrongly. |
| 3 | This machine cannot check: its arithmetic does not reproduce the reference. No verdict. |

## 17. What each checker covers

| Check | `buto verify` (Python) | `buto_check.mjs` (JavaScript) | `er1-verify` |
|---|---|---|---|
| Signature, format, verdict follows from the rules | yes (calls `er1-verify`) | yes (published JS verifier) | yes |
| Chain, order of kinds, key rules | yes | yes | no |
| Seeds derive from the prediction or join hash | yes | yes | no |
| Test worlds regenerated, digest compared | yes | yes | no |
| Both models run again on the test worlds, every measure compared exactly | yes | yes | no |
| Result, held or failed, count of better worlds | yes | yes | no |
| Every rule recomputed from the record | yes | yes | no |
| Texts and replies | yes | yes | no |
| Parent is the pinned public parent, or follows from results | yes | yes | no |
| Child's fixed part equals the parent's | yes | yes | no |
| **Child reproduces by training again** | **yes** | **no (stated in its output)** | no |

A checker that does not train takes the four `run.train` values (`child`, `losses`,
`loss_first`, `loss_last`) from the entry. It still checks that the child is a stored
vector of 4,912 numbers whose first 2,144 are bit-equal to the parent's, that the loss
record is a stored vector of the length section 9 gives, and that `loss_first` and
`loss_last` are the strings of its first and last number.

Not checked by anything: clock time, who holds a key, which machine ran, which model
answered, whether other episodes were run and thrown away, and whether entries were cut
off the end.

## 18. Fixed example values

```
key     = SHA-256("buto/example/1" ‖ 0x00)
        = da1500b002be2abb9949ba10af9e65b493e3bb2b79f2465004a2c387cf5d5e18
words 0..5 = 17409851729723502178, 591396146463266433, 13044002620606204977,
             3020970864092964857, 16874107765238409314, 12687734692004952320
signed(words 0..2) = 0.8875799068016736, -0.9358807013204973, 0.41423359791678593
below(words 0..5, 8) = 2, 1, 1, 1, 2, 0
worlds(key, 4, 3) digest = sha256:3f9255300f537db5f9a3e59837b62ea0e898d2409bf1cce5aa5e1158eeba901f
stored vector [0.0, 1.0, 2.0] = SHA-256 8389aa0536b3f51cc9577c0c6bd1992be2b5edd23d56fbc4c04844029b42b205
self-test = sha256:8d3020113f341639c0ffa5804f5c99912a8d352c3ad7fb2a5cc65db5e47ba6cb

the public parent on worlds(key, 256, 32), digest sha256:c843cd33203c3609e5131553d0a30614bfe2212406dc50cf3906998fc74f1883:
  addressed_mse = 0.0010558245306782137
  overall_mse   = 0.0016774763099447435
  post_edit_mse = 0.0016902254986527609
  unrelated_mse = 0.0017808542083634065
```

These values are test vectors for anyone who writes a checker.

`tests/data/example-record/` is a complete record that uses every kind. It was made with
published keys and a fixed clock by `scripts/make_example.py`, so anyone can make it
again and get the same bytes. `tests/data/example-values.json` holds the measures of
the public parent on `worlds(key above, 256, 32)`.
