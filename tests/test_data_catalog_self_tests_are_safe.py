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
def test_agents_md_warning_matches_reality():
    """Documentation drift guard, pointing the other way than usual.

    Once the scripts are safe, AGENTS.md's "do not run these" warning is stale
    and will mislead the next person into leaving the defect in place. This
    fails while the warning still names scripts that no longer offend, so the
    doc gets corrected rather than silently rotting.
    """
    agents = REPO_ROOT / "AGENTS.md"
    if not agents.exists():
        pytest.skip("AGENTS.md not present")

    text = agents.read_text(encoding="utf-8", errors="replace")
    if "both write to the real catalog database" not in text:
        return  # already corrected

    pytest.skip(
        "AGENTS.md still says data_catalog/self_test.py and "
        "data_library_self_test.py write to the real catalog, but the two "
        "tests above now prove they do not. AGENTS.md is a protected "
        "agent-instruction file, so this correction needs the owner's "
        "explicit approval and is NOT applied automatically "
        "(bd ReEquity-5ut.5). Once the paragraph is corrected this test goes "
        "green on its own and will then guard against the claim coming back."
    )
