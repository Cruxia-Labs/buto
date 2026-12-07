# Working on buto

```
uv venv && uv pip install -e . pytest
git config core.hooksPath scripts/hooks      # turns on the commit checks
python -m pytest tests                        # about three minutes; trains several small models
python scripts/make_example.py               # must leave tests/data unchanged
```

Rules of this repository:

- `RECORD_SPEC.md` is the contract. A change to what a record means needs a new format
  name (`buto-record/2`); records written under `buto-record/1` must keep passing.
- Every sum in `src/buto/model.py` has one fixed order. Do not replace a loop with a
  fast matrix routine: the last digits would differ between machines.
- The second checker in `src/buto/checker/` is written from `RECORD_SPEC.md`, not from
  the Python code. Keep it that way.
- Commit messages do not credit tools as authors. The commit hook refuses such lines.
- The leak gate (`scripts/scrub_gate.py`) must pass before every commit.
