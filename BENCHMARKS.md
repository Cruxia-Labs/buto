# Measurements

Measured on 11 November 2026 on macOS (Apple silicon), buto 0.2.0. Every number here
can be measured again; the commands are given.

## How often does "the child's error will be lower" hold?

Each run is one real episode from the public parent, written through the same gate as
`buto demo`, with a published key and a fixed clock. Run `python3 scripts/measure_base_rates.py`
and you get the same table, run for run.

| Experiment | Runs | Child's error lower | Share | Child error / parent error: lowest | median | highest |
|---|---|---|---|---|---|---|
| `repeat` | 200 | 189 | 94% | 0.8695 | 0.9425 | 1.031 |
| `hot` | 40 | 0 | 0% | 1.0119 | 1.1235 | 1.2765 |
| `gentle` | 40 | 40 | 100% | 0.8329 | 0.8572 | 0.8762 |
| `longer` | 40 | 40 | 100% | 0.8416 | 0.8771 | 0.9329 |
| `quick` | 200 | 157 | 78% | 0.9082 | 0.9712 | 1.0835 |

What this says, and no more:

- For `repeat`, the prediction "lower" held in 189 of 200 runs. It can fail, and it failed 11 times.
- For `hot`, the same prediction failed in every run. The built-in investigator always
  predicts "lower", so its second episode is a recorded failed prediction.
- These are properties of one small model and one task. They are not general facts
  about learning rates.

## Same bits on every machine

| Check | macOS arm64 | Linux arm64 (Docker) | Linux x86-64 (Docker, emulated) |
|---|---|---|---|
| Public parent rebuilt from nothing (12,288 training steps), same hash | yes | yes | yes |
| Arithmetic self-test (`buto selftest`) | pass | pass | pass |
| A record made here is retrained, joined and replicated there | made here, opened on Linux x86-64: pass | | made there, opened on macOS: pass |

Run `sh scripts/cross_platform.sh linux/amd64` to repeat the last row. The x86-64 runs
were in an emulator; real x86-64 hardware runs in CI once the repository is public.

## Time

| Step | macOS arm64 |
|---|---|
| 4,096 training steps | about 8 s |
| `buto demo` (one episode) | about 8.5 s |
| `buto verify` of that record (trains the child again) | about 8.5 s |
| Public parent rebuilt from nothing | about 13 s |

## The ten-minute path on a cold machine

No uv, no Python, an empty cache. The machine's share of the time for the whole path
(install, `demo`, `verify`, a false `claim`, `tamper`, `er1-verify`, `reopen specimen`, `head`):

| Machine | Runs | Machine time |
|---|---|---|
| macOS arm64, new home folder | 3 | 44 s, 44 s, 44 s |
| Linux arm64, fresh Debian container | 3 | 49 s, 44 s, 43 s |
| Linux x86-64, fresh Debian container, emulated | 1 | 71 s |

The rest of the ten minutes is a person reading. `sh scripts/ten_minutes.sh native` and
`sh scripts/ten_minutes.sh docker linux/amd64` repeat this.

## Two checkers

`tests/mutations.py` holds 90 ways to damage or forge the example record. The Python
checker catches all 90. The second checker, written in JavaScript from `RECORD_SPEC.md`
alone, agrees on all 90: the same verdict, and the same entry in 89 (for one forgery the
Python checker stops earlier, because it trains the child again). The two also agree on
40 random forgeries. `buto tamper` shows the one kind of forgery that only training
again can catch.
