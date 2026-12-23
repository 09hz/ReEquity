# Lane: bd ReEquity-5ut.7 — the catalog scan must stop re-hashing unchanged files

Worktree `/home/jesusg/Documents/GitHub/wt-5ut7`, branch `perf/catalog-scan`,
branched from `UI` (`9bffb40`).

## Environment — read first

- This worktree has NO `.venv`. Use the main checkout's interpreter by ABSOLUTE
  path for EVERYTHING:
  `/home/jesusg/Documents/GitHub/ReEquity/.venv/bin/python`
  If you cannot execute it, **STOP and report** — do not substitute another
  Python, uv, or a fresh venv. A pass count from a different environment is
  worthless here.
- Do NOT run `git checkout`, `git switch`, `git reset`, `git merge`, `git push`,
  or `bd close`. Stay on `perf/catalog-scan`. Commit freely on it. Do not touch
  `/home/jesusg/Documents/GitHub/ReEquity` or any other worktree.
- Read `AGENTS.md` in this worktree first. Rules 2, 4, 5 and 6 bind this lane.

## The defect (verified by the parent, not assumed)

`Live/services/data_catalog/scanner.py`:

- `_sha256(path)` at `:22-27` reads the whole file in 1 MiB chunks and SHA256s
  it. **Every file, every scan.**
- The ONLY use of mtime in the whole package is `:317`, which merely RECORDS
  `modified_at` from a `stat()` the scan already took. There is **no
  short-circuit**: nothing compares the stored `(size, mtime)` against the
  current one to skip rehashing an unchanged file.
- `scan_data_folder` (`:258`) is called from
  `data_library_queries.py:294`, which is on the Dash callback path. So the
  whole scan runs **synchronously inside the callback**, with no progress, no
  background job and no timeout.
- `Live/data` accumulates replay caches, Auto Lab run bundles and market bars,
  so this grows without bound. It is fast today only because the directory holds
  two files.

## What to build

### Part 1 (required) — the mtime/size short-circuit

Skip hashing a file whose `(path, size, mtime)` already matches the stored row.

- The stored `modified_at` is an ISO string produced by `_iso_from_timestamp`
  (`:44-47`), which is `datetime.fromtimestamp(value, timezone.utc).isoformat()`.
  Comparing a fresh `st_mtime` to that string means formatting the new value the
  SAME way and comparing the formatted strings, OR storing the raw epoch. Pick
  one and be explicit; a float-vs-string comparison that silently never matches
  would make the short-circuit a no-op that still passes a naive test. **Write
  the test that proves a second scan does NOT rehash**, by counting `_sha256`
  calls (monkeypatch/wrap it), not by timing it.
- Size must be part of the key. mtime alone misses a same-timestamp edit.
- A file whose size or mtime DID change must still be rehashed. Test both
  directions: unchanged file -> 0 hash calls; touched/edited file -> 1 hash call.
- Preserve `modified_at`/`indexed_at` semantics exactly. Read the long comment at
  `:34-47` before touching them: those columns were previously hardcoded to `""`
  and that broke the Data Library's `ORDER BY modified_at DESC, indexed_at DESC,
  file_name ASC` down to alphabetical. Do not regress that. Pin it with a
  characterization test FIRST if you are going to touch the ordering path.
- A changed hash must still update every derived field (classification, symbol,
  theme, tags). Skipping the hash must not accidentally skip a re-index of a
  file that genuinely changed.

### Part 2 (required) — get it off the Dash callback thread

Move the scan onto **the existing background-job pattern** already used by the
replay range jobs and the Auto Lab runner, which report progress properly.
AGENTS.md rule 6: do not invent a second job mechanism. FIND the existing one
first, name it in your report with `path:line`, and follow it. If after looking
you conclude no reusable pattern exists, **say so explicitly and stop at Part 1**
rather than inventing one — a half-built second job system is worse than the
synchronous scan.

Requirements if you do proceed: a progress signal the UI can render, and a
timeout. The scan must not be able to hang the UI forever.

## Safety — this one has bitten the repo before

`Live/services/data_catalog/self_test.py` and `data_library_self_test.py` used
to write to the REAL catalog at `Live/data/catalog/data_catalog.sqlite`. That was
fixed under `bd ReEquity-5ut.5`, and
`tests/test_data_catalog_self_tests_are_safe.py` now enforces it mechanically —
it snapshots the real database and restores it if the hash changes.

**Your tests must confine every write to a `TemporaryDirectory`.** If
`tests/test_data_catalog_self_tests_are_safe.py` fails, you have reintroduced a
live-catalog write; fix your code, do not touch that test.

## Rules you will be checked against

- Rule 2: **no version-prefixed identifiers** (`_v24_8_3_*`). None.
- Rule 3: no version-stamped test files. Name tests for the behaviour.
- Rule 5: never fix a failing test by editing it to match the code.
- Rule 4: a patch is not done until it is wired into a live call path, covered
  by a test, and the old path DELETED. If you add a skip path, the unconditional
  rehash must be gone, not merely bypassed.
- Rule 1: do not append anything to `Live/app.py`.
- Scope: research tool, not a broker. No order-placement paths.

## Prove your tests are load-bearing

For the short-circuit, revert ONLY the behavioural line(s) — keep every new
symbol DEFINED, so the tests stay importable; a file-level revert gives an
ImportError, which is NOT RED for the right reason — and show the assertion
message about the hash-call COUNT. Report the actual assertion text.

A syntactically broken mutation (IndentationError, SyntaxError) proves only that
the file stopped parsing. Mutate behaviour, never syntax. Verify your mutation
still parses before running the suite.

## Gate — all of it, with real output

```bash
P=/home/jesusg/Documents/GitHub/ReEquity/.venv/bin/python
cd /home/jesusg/Documents/GitHub/wt-5ut7
$P -m pytest -q | tail -3
$P -m pytest --collect-only -q | tail -2        # COLLECTED must equal PASSED
MARKET_DATA_PROVIDER=csv timeout 90 $P Live/app.py 2>&1 | grep -i health
```

Baseline on this branch point is **718 passed / 718 collected**, and boot must
report `[HEALTH] 12 of 12`. `exit 124` from `timeout` is the timeout, not a
failure. READ the boot output: every subsystem registers inside a `try/except`
with `suppress_callback_exceptions=True`, so a line like
`[DATA LIBRARY] callback registration skipped: ...` is a FAILURE, not a notice.
Collected must equal passed — a whole test FILE can go missing while everything
still "passes".

Also report, as a measurement rather than a claim: the number of `_sha256` calls
on a first scan vs an immediate second scan over the same synthetic tree.

## Report back

What is verified vs merely written. Exact suite numbers. The boot health line.
Whether you did Part 2 and which existing job pattern you followed (`path:line`)
or why you stopped at Part 1. Anything your evidence does NOT cover. Do not close
the bead.
