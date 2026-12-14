# buto

[![PyPI](https://img.shields.io/badge/PyPI-buto_0.2.0-EB0F10?style=flat-square)](https://pypi.org/project/buto/)
[![License: Apache 2.0](https://img.shields.io/badge/License-Apache_2.0-111111?style=flat-square)](LICENSE)
[![Determinism: Bit-Exact CPU](https://img.shields.io/badge/Determinism-Bit--Exact_CPU-111111?style=flat-square)](#what-a-passing-check-means)
[![Telemetry: Zero](https://img.shields.io/badge/Telemetry-Zero_Egress-111111?style=flat-square)](#how-it-works-in-five-sentences)

**A research loop you can check in ten minutes.** buto runs one small
machine-learning study on your laptop: it records a prediction, trains a model,
tests it on data that did not exist when the prediction was made, and records a
conclusion. Then you, or anyone else, recompute every number offline.

```
uvx buto demo
```

No account, no key, no GPU. About 15 MB of downloads (more if uv has to fetch Python
itself), then about 10 seconds of work.

```
buto 0.2.0: one research episode, recorded step by step

  question: On fresh worlds with 32 edits each, is the child's error lower than the unchanged parent's?

   0  episode.open      experiment 'repeat': Train 4,096 more steps with the same settings.
   1  prediction.record scripted/1 predicts the child's error will be LOWER; no training data or test data exists yet
   2  run.train         child trained in 7.9 s; loss 0.001365 -> 0.001277; its data and order come from the prediction's hash
   3  draw.fresh        256 test worlds with 32 edits each, drawn from the prediction's hash
   4  run.eval          parent error 0.0016444643257021714
   5  run.eval          child  error 0.0015784074620609032
   6  result.deliver    child is LOWER; better on 156 of 256 worlds; the prediction HELD
   7  conclusion.revise accepted, by scripted/1
   8  claim.make        REFUSED  e1.metric.child.post_edit_mse stated as 0.0016444643257021714; the record holds 0.0015784074620609032
```

Captured on 11 November 2026 on macOS (Apple silicon). Your numbers will differ,
because your prediction entry has another hash, and everything after it derives
from that hash. Your prediction may also **fail**. In our measurement it held in
189 of 200 runs. A failed prediction is recorded as failed.

## The ten minutes

| Minute | Type this | What you see |
|---|---|---|
| 0 to 2 | `uvx buto demo` | One full episode, and one planted false claim refused. |
| 2 to 4 | `uvx --offline buto verify` | Every number recomputed. The child is trained again and must come out the same, bit for bit. |
| 4 to 5 | `uvx buto claim --value <number>` (copy the ready-made line at the end of the demo output) | You claim that the child's error is the parent's number. The claim is refused, the refusal becomes part of the record, and the exit code is 1. |
| 5 to 6 | `uvx buto tamper` | Four forgeries of your record. Three carry valid signatures. `buto verify` rejects all four. |
| 6 to 7 | `uvx er1-verify@1.0.1 'buto-record/receipts/'*.json` | A tool that is not buto accepts every entry, the refused ones too: a refusal (`verdict=HALT`) is a correctly recorded entry. |
| 7 to 9 | `uvx buto reopen specimen` | You become the second operator on a record you did not make, and test its results again. |
| 9 to 10 | `uvx buto head` | One line that names your record as it is now. |

Run these in the folder where you ran the demo; they look for `./buto-record`. Most of the
ten minutes is reading. The commands themselves take under a minute. A record only
grows: `claim`, `reopen` and `continue` each add entries, and nothing is ever removed.

- A **specimen** is a record that ships inside buto. It was made on a Linux machine with
  a key that nobody kept. `reopen` checks it, joins it with your own key, and tests both
  of its results again on new worlds. Those worlds derive from the hash of your join
  entry, so the record's author could not choose them.
- `er1-verify` prints `(unpinned)` because you did not tell it which key to expect.

If `uvx` is missing: `curl -LsSf https://astral.sh/uv/install.sh | sh`, then open a new
terminal (or run `. "$HOME/.local/bin/env"`).

## What a passing check means

Every number in the record was computed again on your machine: the training data,
the training run itself, the test worlds, both models on those worlds, every
measure, and every rule the gate applied. The results must match **exactly**, to
the last bit. There is no tolerance.

The training data, its order and the test worlds derive from the hash of the signed
prediction entry. So they could not be computed before the prediction was recorded.

## What it does not mean

- **Not when.** The record proves the order of its entries. It proves nothing about clock time.
- **Not the only attempt.** Whoever holds the key can run many episodes and show one.
  If you want to rule that out, post the line from `buto head` before you look.
  `buto continue --pause` stops right after the prediction so that you can.
- **Not complete.** A check proves a valid chain up to its last entry. Entries cut off
  the end cannot be seen, unless a head was published (`buto verify --head`).
- **Not who.** A key proves that the same key signed. It does not prove who held it,
  which machine ran, or which model answered.
- **Not meaning.** The gate refuses a wrong number and a typed measurement. It does not
  judge reasoning. A false sentence with no number in it passes.
- **Not science at scale.** The trained part of the model is 2,768 numbers. This shows
  a record, not a discovery.
- `er1-verify` checks each entry's signature, format and verdict logic. It does not
  check the numbers. `buto verify` and the second checker do.

## How it works, in five sentences

1. Every step is one signed entry in a folder, and each entry names the one before it.
   Each entry is an [ER1](https://github.com/Cruxia-Labs/er1-spec) receipt, a format that
   was public before buto existed.
2. The investigator returns text. Only the gate writes entries, and it computes what
   each entry must state.
3. All arithmetic uses plain `+ - * /` in one fixed order, so every machine gets the
   same bits. The public parent model rebuilds to the same hash on macOS and Linux.
4. An investigator cannot type a measurement. It can only point at a recorded one.
   A conclusion that contradicts the delivered result is refused and kept.
5. The check recomputes instead of trusting. A forged record with valid signatures
   fails, because signatures prove who wrote it, not what is true in it.

The rules are in [RECORD_SPEC.md](RECORD_SPEC.md). A second checker,
`src/buto/checker/buto_check.mjs`, was written in another language from that document
alone. It recomputes everything except the training run, and says so. Run it with
`uvx buto second-check` (it needs Node 18 or newer). `buto tamper` shows the one forgery
that only training again can catch.

## The experiments

An episode starts from a parent model and trains a child. The investigator picks one
admitted experiment and predicts whether the child's error will be lower on fresh
worlds. The built-in investigator is a fixed rule that always predicts "lower". It is
sometimes wrong.

| Experiment | What is done to the parent | Runs | Child's error lower | Child error / parent error (median) |
|---|---|---|---|---|
| `repeat` | 4,096 more steps, same settings | 200 | 189 (94%) | 0.94 |
| `hot` | 4,096 more steps, learning rate three times as large | 40 | 0 (0%) | 1.12 |
| `gentle` | 4,096 more steps, learning rate one third as large | 40 | 40 (100%) | 0.86 |
| `longer` | 4,096 more steps on worlds with 4 edits each | 40 | 40 (100%) | 0.88 |
| `quick` | 256 more steps, same settings | 200 | 157 (78%) | 0.97 |

Each run is a real episode with a published key and a fixed clock, so
`python3 scripts/measure_base_rates.py` reproduces this table.

## A live model as the investigator (optional, off the clock)

```
uvx buto continue --investigator ollama:qwen3:4b                    # a local model you have already pulled
uvx --with anthropic buto continue --investigator claude            # your own key in ANTHROPIC_API_KEY
uvx --with openai buto continue --investigator openai:<model>       # your own key in OPENAI_API_KEY
```

The model is shown the record as text and nothing else. Its reply is stored as it
came. A reply that breaks a rule is recorded as refused; small models are refused
often. A model that cannot be reached records nothing.

## Publishing a head, so that nobody can say you ran it many times

```
uvx buto continue --pause                         # the next episode stops right after the prediction
uvx buto head                                     # post this line somewhere public
uvx buto continue                                 # then finish the episode
uvx buto verify --head "<the line you posted>"    # anyone can check that the record still contains it
```

## Break it

A break is a record that `buto verify` passes although an admitted number differs
from what its run recomputes to, a seed does not derive from the prediction, the
child does not reproduce from its settings, or the parent is not the model the record
must start from. See [SECURITY.md](SECURITY.md) for how to report one.

## Requirements

macOS or Linux (glibc 2.28 or newer), and [uv](https://docs.astral.sh/uv/). Python 3.10
or newer; uv fetches one if needed. On an old Linux, `uvx --no-build buto demo` fails
fast instead of compiling.

## Not solved yet

- No outside clock. An order proven inside a record is not a date.
- No way to show that a record is complete without a head published elsewhere.
- One small task. The record format does not depend on it, but only this one is built.
- Bit-exact agreement was confirmed on macOS arm64, Linux arm64 and Linux x86-64. The
  x86-64 run was in an emulator; real hardware runs in CI once the repository is public.

Apache-2.0. See [LICENSE](LICENSE) and [NOTICE](NOTICE).

---

**Cruxia-Labs Ecosystem:** [`cruxia`](https://github.com/Cruxia-Labs/cruxia) · [`onesesh`](https://github.com/Cruxia-Labs/onesesh) · [`collexiv-capsules`](https://github.com/Cruxia-Labs/collexiv-capsules) · [`er1-spec`](https://github.com/Cruxia-Labs/er1-spec) · [`sagrada-linter`](https://github.com/Cruxia-Labs/sagrada-linter) · [`sagrada-distill`](https://github.com/Cruxia-Labs/sagrada-distill) · [`sagrada-mcp`](https://github.com/Cruxia-Labs/sagrada-mcp) · [`campanile`](https://github.com/Cruxia-Labs/campanile)
