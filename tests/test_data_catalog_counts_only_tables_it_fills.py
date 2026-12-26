"""The Data Library's catalog counts report only tables the catalog fills.

bd ReEquity-5ut.9. The catalog used to create, and ``DataCatalogStore.counts()``
used to report, four tables that no code in any revision ever wrote to:
artifact_csv_rows, experiment_runs, strategy_registry and
symbol_universe_snapshots. Their counts were zero by construction, so the
health numbers described tables that could never have content.

Catalogs created before the fix still contain those tables. They are left on
disk (no destructive migration) but must never be counted or re-keyed.

ISOLATION: every catalog here lives in a TemporaryDirectory.
"""
from __future__ import annotations

import sqlite3
import tempfile
from pathlib import Path

import pytest

from services.data_catalog.migrations import migrate_artifact_ids_to_paths
from services.data_catalog.scanner import scan_data_folder
from services.data_catalog.storage import DataCatalogStore, default_data_catalog_paths

NEVER_WRITTEN = (
    "artifact_csv_rows",
    "experiment_runs",
    "strategy_registry",
    "symbol_universe_snapshots",
)


@pytest.fixture
def live_root():
    with tempfile.TemporaryDirectory() as tmp:
        yield Path(tmp) / "Live"


def _tables(db_path: Path) -> set[str]:
    with sqlite3.connect(db_path) as conn:
        return {
            row[0]
            for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")
        }


def test_every_counted_table_is_filled_by_one_scan(live_root):
    folder = live_root / "data" / "research"
    folder.mkdir(parents=True)
    (folder / "packet.json").write_text('{"a": 1}', encoding="utf-8")
    (folder / "rows.csv").write_text("a,b\n1,2\n", encoding="utf-8")
    (folder / "note.md").write_text("# Title\n\nbody\n", encoding="utf-8")
    store = DataCatalogStore(default_data_catalog_paths(live_root)["db_path"])

    scan_data_folder(live_root, store=store)
    counts = store.counts()

    empty = sorted(table for table, n in counts.items() if n == 0)
    assert not empty, f"counts() reports tables a full scan leaves empty: {empty}"
    assert not set(NEVER_WRITTEN) & set(counts)


def test_a_fresh_catalog_does_not_create_the_never_written_tables(live_root):
    db_path = default_data_catalog_paths(live_root)["db_path"]
    DataCatalogStore(db_path)

    assert not set(NEVER_WRITTEN) & _tables(db_path)


def test_an_old_catalog_keeps_its_legacy_tables_but_they_are_not_counted(live_root):
    db_path = default_data_catalog_paths(live_root)["db_path"]
    db_path.parent.mkdir(parents=True)
    with sqlite3.connect(db_path) as conn:
        for table in NEVER_WRITTEN:
            conn.execute(f"CREATE TABLE {table} (artifact_id TEXT)")
            conn.execute(f"INSERT INTO {table} (artifact_id) VALUES ('legacy')")

    store = DataCatalogStore(db_path)
    counts = store.counts()
    migration = migrate_artifact_ids_to_paths(live_root, db_path=db_path, dry_run=True)

    assert not set(NEVER_WRITTEN) & set(counts)
    assert not set(NEVER_WRITTEN) & set(migration["dependent_row_counts_before"])
    assert set(NEVER_WRITTEN) <= _tables(db_path), "legacy tables must not be dropped"
    with sqlite3.connect(db_path) as conn:
        for table in NEVER_WRITTEN:
            assert conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0] == 1
