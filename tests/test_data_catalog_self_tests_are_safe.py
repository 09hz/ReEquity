"""The data_catalog self-tests must not write to the user's real catalog.

AGENTS.md carries a standing warning not to run two scripts:

    Do not run Live/services/data_catalog/self_test.py or
    data_library_self_test.py - both write to the real catalog database at
    Live/data/catalog/data_catalog.sqlite.

That warning is a workaround for a defect (bd ReEquity-5ut.5), and a warning in
a document cannot stop anyone. This test enforces it mechanically.

The two original offences:

* self_test.py ended by running scan_data_folder(live_root) against the real
  store and printing the counts. It asserted NOTHING - the step could not fail
  and did not affect the exit code - while writing rows to the live database on
  every run.
* data_library_self_test.py queried the real catalog read-only, and then, if it
  came back empty, RE-RAN the scan with do_scan=True to populate it. The empty
  case is precisely a fresh install, so the test mutated production exactly
  when the user had least expected it to.

Both now confine their writes to a synthetic tree in a TemporaryDirectory.

SAFETY: this test snapshots the real database before running anything and
restores it if the hash changed, so a regression is REPORTED rather than left
on disk. A test that proves damage by doing damage is not acceptable.
"""
from __future__ import annotations

import hashlib
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]
LIVE_ROOT = REPO_ROOT / "Live"
REAL_DB = LIVE_ROOT / "data" / "catalog" / "data_catalog.sqlite"

SELF_TESTS = [
    "services/data_catalog/self_test.py",
    "services/data_catalog/data_library_self_test.py",
]


def _fingerprint(path: Path) -> str:
    """Hash the database, or report its absence.

    Absence matters as much as content: on a fresh install the file does not
    exist, and a self-test that CREATES it has also mutated the install.
    """
    if not path.exists():
        return "ABSENT"
    return hashlib.sha256(path.read_bytes()).hexdigest()


@pytest.mark.slow
@pytest.mark.parametrize("script", SELF_TESTS)
def test_self_test_does_not_touch_the_real_catalog(script, tmp_path):
    target = LIVE_ROOT / script
    if not target.exists():
        pytest.skip(f"{script} no longer exists")

    before = _fingerprint(REAL_DB)
    backup = None
    if before != "ABSENT":
        backup = tmp_path / "catalog_backup.sqlite"
        shutil.copy2(REAL_DB, backup)

    env = dict(os.environ)
    env.update(
        {
            "ALGOTRADER_ENABLE_QUANT_WIRING": "0",
            "ALGOTRADER_ENABLE_DIRECT_PRODUCER_WIRING": "0",
            "ALGOTRADER_ARTIFACT_DB_INGEST": "0",
            "MARKET_DATA_PROVIDER": "csv",
            "PYTHONPATH": str(LIVE_ROOT),
        }
    )

    proc = subprocess.run(
        [sys.executable, script],
        cwd=LIVE_ROOT,
        env=env,
        capture_output=True,
        text=True,
        timeout=300,
    )

    after = _fingerprint(REAL_DB)

    # Put the user's database back before asserting anything, so a failure
    # leaves no damage behind.
    restored = False
    if after != before:
        if backup is not None:
            shutil.copy2(backup, REAL_DB)
            restored = True
        elif before == "ABSENT" and REAL_DB.exists():
            REAL_DB.unlink()
            restored = True

    assert after == before, (
        f"{script} MUTATED the real catalog at {REAL_DB}.\n"
        f"  before: {before}\n  after:  {after}\n"
        f"  restored from backup: {restored}\n"
        "Confine every write to a TemporaryDirectory (bd ReEquity-5ut.5).\n"
        f"--- stdout ---\n{proc.stdout[-2000:]}"
    )

    assert proc.returncode == 0, (
        f"{script} exited {proc.returncode}\n"
        f"--- stdout ---\n{proc.stdout[-2000:]}\n--- stderr ---\n{proc.stderr[-2000:]}"
    )


@pytest.mark.slow
@pytest.mark.parametrize("script", SELF_TESTS)
def test_self_test_treats_a_zero_byte_catalog_as_absent(script, tmp_path):
    """A zero-byte database file is not a catalog.

    The bd ReEquity-34h guard asked ``real_db.exists()``, which a zero-byte
    file satisfies -- so the self-test would open it, the schema DDL would run,
    and the manufactured nine-table catalog 34h existed to prevent would come
    back. This is not hypothetical: any read path reaching ``sqlite3.connect()``
    on that path plants exactly such a file, and the Quant Dashboard's
    ``load_quant_dashboard()`` does (bd ReEquity-bx7). That is how it was
    found -- a verification run planted the file and the sibling test above went
    red on the next full suite run.

    So stage the zero-byte case explicitly rather than waiting to be surprised
    by it again.
    """
    target = LIVE_ROOT / script
    if not target.exists():
        pytest.skip(f"{script} no longer exists")

    stashed = None
    if REAL_DB.exists():
        stashed = REAL_DB.parent / f"{REAL_DB.name}.pytest-stash-zero"
        os.replace(REAL_DB, stashed)

    try:
        REAL_DB.parent.mkdir(parents=True, exist_ok=True)
        REAL_DB.touch()
        assert REAL_DB.stat().st_size == 0, "failed to stage the zero-byte case"

        env = dict(os.environ)
        env.update(
            {
                "ALGOTRADER_ENABLE_QUANT_WIRING": "0",
                "ALGOTRADER_ENABLE_DIRECT_PRODUCER_WIRING": "0",
                "ALGOTRADER_ARTIFACT_DB_INGEST": "0",
                "MARKET_DATA_PROVIDER": "csv",
                "PYTHONPATH": str(LIVE_ROOT),
            }
        )
        proc = subprocess.run(
            [sys.executable, script],
            cwd=LIVE_ROOT,
            env=env,
            capture_output=True,
            text=True,
            timeout=300,
        )
        grew_to = REAL_DB.stat().st_size if REAL_DB.exists() else 0
        if REAL_DB.exists():
            REAL_DB.unlink()
    finally:
        if stashed is not None:
            os.replace(stashed, REAL_DB)

    assert grew_to == 0, (
        f"{script} wrote {grew_to} bytes into a zero-byte catalog at {REAL_DB}. "
        "An empty file is not a catalog: it must be treated as absent, not "
        "opened and populated with a schema (bd ReEquity-34h, bd ReEquity-bx7). "
        "Guard on exists() AND st_size > 0.\n"
        f"--- stdout ---\n{proc.stdout[-2000:]}"
    )
    assert proc.returncode == 0, (
        f"{script} exited {proc.returncode} with a zero-byte catalog\n"
        f"--- stdout ---\n{proc.stdout[-2000:]}\n--- stderr ---\n{proc.stderr[-2000:]}"
    )


@pytest.mark.slow
@pytest.mark.parametrize("script", SELF_TESTS)
def test_self_test_does_not_create_an_absent_catalog(script, tmp_path):
    """The absent case, exercised deliberately instead of by luck.

    ``test_self_test_does_not_touch_the_real_catalog`` above only reaches the
    ABSENT branch on a machine that happens not to have a catalog yet. On the
    maintainer's checkout the 372 MB database exists, so the branch never ran
    and the defect in bd ReEquity-34h hid for a full session: ``do_scan=False``
    writes no ROWS but still creates the file and its nine-table schema, so a
    fresh install got a catalog manufactured by a test run.

    This test forces the branch by moving the database aside with ``os.replace``
    -- atomic, O(1) on one filesystem, and cheaper and safer than the 372 MB
    ``shutil.copy2`` the sibling test performs -- and restores it in a
    ``finally`` so an assertion failure cannot leave the user without a catalog.
    """
    target = LIVE_ROOT / script
    if not target.exists():
        pytest.skip(f"{script} no longer exists")

    stashed = None
    if REAL_DB.exists():
        stashed = REAL_DB.parent / f"{REAL_DB.name}.pytest-stash"
        os.replace(REAL_DB, stashed)

    try:
        assert not REAL_DB.exists(), "failed to stage the absent-catalog case"

        env = dict(os.environ)
        env.update(
            {
                "ALGOTRADER_ENABLE_QUANT_WIRING": "0",
                "ALGOTRADER_ENABLE_DIRECT_PRODUCER_WIRING": "0",
                "ALGOTRADER_ARTIFACT_DB_INGEST": "0",
                "MARKET_DATA_PROVIDER": "csv",
                "PYTHONPATH": str(LIVE_ROOT),
            }
        )
        proc = subprocess.run(
            [sys.executable, script],
            cwd=LIVE_ROOT,
            env=env,
            capture_output=True,
            text=True,
            timeout=300,
        )
        created = REAL_DB.exists()
        size = REAL_DB.stat().st_size if created else 0
        if created:
            REAL_DB.unlink()
    finally:
        if stashed is not None:
            os.replace(stashed, REAL_DB)

    assert not created, (
        f"{script} CREATED the real catalog at {REAL_DB} ({size} bytes) when it "
        "did not exist. Opening the store runs its schema DDL, so a read-only "
        "query is not side-effect free on a fresh install (bd ReEquity-34h). "
        "Check the path exists before querying it.\n"
        f"--- stdout ---\n{proc.stdout[-2000:]}"
    )
    assert proc.returncode == 0, (
        f"{script} exited {proc.returncode} with the catalog absent\n"
        f"--- stdout ---\n{proc.stdout[-2000:]}\n--- stderr ---\n{proc.stderr[-2000:]}"
    )
    assert "NOT written" not in proc.stdout or "does not exist" in proc.stdout, (
        f"{script} claims it read the real catalog, but there was none to read. "
        "A test that misreports what it touched is worse than one that fails.\n"
        f"--- stdout ---\n{proc.stdout[-2000:]}"
    )


@pytest.mark.slow
def test_agents_md_warning_matches_reality():
    """Documentation drift guard, pointing the other way than usual.

    While the scripts were unsafe, AGENTS.md's "do not run these" warning was
    correct. Now that the two tests above prove they confine their writes to a
    TemporaryDirectory, that warning is actively harmful: it tells the next
    person the defect is still there, so nobody removes the workaround.

    The owner approved the correction on 2026-11-30 (bd ReEquity-5ut.5), so
    this is now an assertion rather than a skip. It guards both directions --
    the stale claim must not come back, and the paragraph must keep saying the
    scripts are safe.
    """
    agents = REPO_ROOT / "AGENTS.md"
    if not agents.exists():
        pytest.skip("AGENTS.md not present")

    text = agents.read_text(encoding="utf-8", errors="replace")

    assert "both write to the real catalog database" not in text, (
        "AGENTS.md claims the data_catalog self-tests write to the real "
        "catalog. The two tests above prove they do not. If someone "
        "reintroduced that write, those tests fail instead -- so this is doc "
        "drift, and the paragraph should be corrected (bd ReEquity-5ut.5)."
    )
    assert "are\nsafe to run" in text or "are safe to run" in text, (
        "the AGENTS.md paragraph about the data_catalog self-tests should "
        "state that they are safe to run; it appears to have been reworded "
        "into something this guard no longer recognises"
    )
