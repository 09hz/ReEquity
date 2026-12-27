# Lint, format and type check

bd ReEquity-37j.6. Tools: ruff 0.17.8 (lint + format) and mypy 2.5.0, pinned in
`requirements-dev.txt` and `.pre-commit-config.yaml`. Configuration lives in
`pyproject.toml` (`[tool.ruff]`, `[tool.mypy]`). None of this runs under pytest.

## The gate is a ratchet, not a clean run

The codebase had several hundred findings when the tools were adopted and was
deliberately NOT reformatted or fixed in bulk. Instead:

- `scripts/lint_baseline.json` records the count of violations per file and per
  rule for `ruff check`, `ruff format --check` and `mypy`.
- `scripts/lint_ratchet.py` reruns all three and fails if any (file, rule) count
  is higher than the baseline. A file absent from the baseline must be clean and
  formatted, so every new file starts clean.
- After fixing violations, `python scripts/lint_ratchet.py --update` lowers the
  baseline. It refuses while any regression exists, so the baseline only goes
  down. Commit the lowered baseline with the fix.

```bash
pip install -r requirements-dev.txt
pre-commit install                     # runs the ratchet on every commit
pre-commit run --all-files             # or by hand
python scripts/lint_ratchet.py         # same check, without pre-commit

# Without installing anything into the project venv (uv fetches the pins):
uv run --no-project --python 3.13 --with ruff==0.17.8 --with mypy==2.5.0 \
    python scripts/lint_ratchet.py
```

If ruff or mypy is not importable, the ratchet exits 2 with this hint rather
than reporting zero findings.

pytest does not run the ratchet over the repo.
`tests/test_lint_ratchet_fails_only_on_new_violations.py` tests the ratchet's
counting logic with canned output. Three of its tests also run the real tools
on a throwaway file to confirm the parsers still match what the pinned versions
print. Those three skip when ruff/mypy are absent. The gate interpreter must
therefore have `requirements-dev.txt` installed, or nothing in the gate notices
when the parsers drift from the tools (bd ReEquity-0ei). For a uv-created venv,
which has no pip of its own:

```bash
uv pip install --python .venv/bin/python -r requirements-dev.txt
```

With the tools present the suite reports those three as passed, not skipped,
and `.venv/bin/python scripts/lint_ratchet.py` runs the ratchet directly.

## Baseline at adoption (2026-12-26)

| Tool | Findings | Files |
|---|---|---|
| `ruff check` (select E, W, F, B; E501 ignored) | 137 | see baseline |
| `ruff format --check` (line-length 100) | 324 files unformatted (of ~386) | |
| `mypy` (lenient, see below) | 243 errors in 66 files | |

ruff by rule: F401 unused-import 87, B905 zip-without-strict 12, W292 10,
E402 6, B023 4, F841 4, B010 3, E741 2, B009 2, E731 2, F821 2, W293 1, E401 1,
B018 1.

mypy by code: arg-type 98, assignment 37, union-attr 27, operator 22,
attr-defined 14, var-annotated 10, misc 9, call-arg 9, no-redef 4,
truthy-function 3, index 3, others.

The two F821 (undefined name) findings are real defects, filed as
bd ReEquity-tus (`newsroom_callbacks.py` uses `re` without importing it) and
bd ReEquity-gwi (unreachable replay-slider branch in `callbacks.py` referencing an
undefined `current_idx`). The four B023 findings (closures over loop variables
in `universe_runner.py`, `walk_forward_runner.py`, `strategy_grammar_guard.py`)
are worth reviewing for the same reason.

## Why mypy is configured the way it is

- Untyped function bodies are not checked (`check_untyped_defs = false`), except
  in the packages listed under `[[tool.mypy.overrides]]`, which were already
  clean with that check on. Add a package there once it is clean; never remove
  one to hide an error.
- `no_site_packages = true`: third-party packages are never read, so every
  import of dash/pandas/etc. is `Any`. This keeps the error count identical in
  the dev venv and in the pre-commit hook's isolated environment, which is what
  makes a count baseline meaningful. Tightening this is a later step.

## Widening the rules

Add rules to `select` (or flip mypy flags) deliberately, and re-baseline in the
same change: delete the baseline and run `python scripts/lint_ratchet.py --init`
(which refuses to overwrite an existing baseline), then review the new counts in
the diff.
