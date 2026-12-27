"""Reading the Data Catalog must leave the database file byte-for-byte alone.

bd ReEquity-ixx. The Research Loop persists its typed runs into the same file
the Data Library reads, Live/data/catalog/data_catalog.sqlite. After one loop
run on a fresh install that file holds ONLY the quant-schema tables
(experiment_runs, backtest_runs, ...) and no data_artifacts table at all, in
SQLite's default rollback-journal mode.

The Data Library query layer then opened it through ``DataCatalogStore``, whose
constructor ran the catalog's ``CREATE TABLE IF NOT EXISTS`` DDL and whose
connections set ``PRAGMA journal_mode=WAL``. Both are persistent writes: five
tables appeared in the user's database and the header flipped to WAL, all from
a call documented as "read the catalog, never scans". data_library_self_test.py
printed "The real catalog was read but NOT written" while doing it.

A populated catalog hid this, because there both statements are no-ops. So the
fixture here is the triggering shape -- quant tables only, rollback journal --
built with the real quant-schema migration rather than a hand-written guess.
"""

from __future__ import annotations

import hashlib
import sqlite3
import sys
from pathlib import Path

import pytest

LIVE_ROOT = Path(__file__).resolve().parents[1] / "Live"
if str(LIVE_ROOT) not in sys.path:
    sys.path.insert(0, str(LIVE_ROOT))

from services.data_catalog.data_library_queries import (  # noqa: E402
    get_artifact_preview,
    get_catalog_filter_options,
    load_catalog_view,
    query_artifacts,
)
from services.data_catalog.storage import (  # noqa: E402
    COUNTED_TABLES,
    DataCatalogStore,
    default_data_catalog_paths,
)
from services.quant_schema.migrations import migrate_quant_schema  # noqa: E402


def _sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _tables(path: Path) -> set[str]:
    conn = sqlite3.connect(f"{path.resolve().as_uri()}?mode=ro", uri=True)
    try:
        return {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    finally:
        conn.close()


@pytest.fixture
def live_root(tmp_path: Path) -> Path:
    live = tmp_path / "Live"
    live.mkdir()
    (live / "app.py").write_text("# synthetic Live root marker\n", encoding="utf-8")
    return live


@pytest.fixture
def quant_only_catalog(live_root: Path) -> Path:
    """The file a Research Loop run leaves behind: quant tables, no catalog tables."""
    db = default_data_catalog_paths(live_root)["db_path"]
    db.parent.mkdir(parents=True)
    conn = sqlite3.connect(db)
    try:
        migrate_quant_schema(conn)
        conn.commit()
    finally:
        conn.close()
    assert "experiment_runs" in _tables(db)
    assert "data_artifacts" not in _tables(db), "fixture must lack the catalog tables"
    return db


def _read_everything(live_root: Path) -> dict:
    view = load_catalog_view(live_root=live_root, limit=25)
    query_artifacts(live_root=live_root, search="AMD")
    get_catalog_filter_options(live_root)
    get_artifact_preview(live_root=live_root, artifact_id="no-such-artifact")
    return view


def test_reading_a_quant_only_catalog_leaves_its_bytes_unchanged(live_root, quant_only_catalog):
    before_hash = _sha(quant_only_catalog)
    before_tables = _tables(quant_only_catalog)

    view = _read_everything(live_root)

    assert _tables(quant_only_catalog) == before_tables, (
        "the read path created tables in the user's database: "
        f"{sorted(_tables(quant_only_catalog) - before_tables)}"
    )
    assert _sha(quant_only_catalog) == before_hash, "the read path rewrote the database file"
    # It still reads as an empty catalog rather than failing.
    assert view["artifacts"] == []
    assert view["counts"] == {table: 0 for table in COUNTED_TABLES}


def test_reading_an_absent_catalog_does_not_create_it(live_root):
    db = default_data_catalog_paths(live_root)["db_path"]
    view = _read_everything(live_root)
    assert not db.exists(), "a read created the catalog file"
    assert not db.parent.exists(), "a read created the catalog directory"
    assert view["counts"] == {table: 0 for table in COUNTED_TABLES}


def test_reading_a_zero_byte_catalog_leaves_it_empty(live_root):
    db = default_data_catalog_paths(live_root)["db_path"]
    db.parent.mkdir(parents=True)
    db.touch()
    _read_everything(live_root)
    assert db.stat().st_size == 0


def test_a_populated_wal_catalog_still_reads_and_is_unchanged(live_root):
    """The read-only path must keep working on a real, scanned catalog."""
    db = default_data_catalog_paths(live_root)["db_path"]
    writer = DataCatalogStore(db)
    writer.upsert_artifact(
        {
            "artifact_id": "a1",
            "artifact_type": "report",
            "file_path": "data/reports/note.md",
            "file_name": "note.md",
            "extension": "md",
            "size_bytes": 10,
            "sha256": "x",
            "indexed_at": "2026-01-01T00:00:00Z",
            "modified_at": "2026-01-01T00:00:00Z",
            "symbol": "AMD",
            "tags_json": "[]",
            "metadata_json": "{}",
        }
    )
    writer.upsert_markdown("a1", {"title": "Note", "preview_text": "AMD synthetic note body text"})
    before = _sha(db)

    view = load_catalog_view(live_root=live_root, limit=25)
    preview = get_artifact_preview(live_root=live_root, artifact_id="a1")

    assert [a["artifact_id"] for a in view["artifacts"]] == ["a1"]
    assert view["counts"]["data_artifacts"] == 1
    assert "AMD synthetic note body text" in preview
    assert _sha(db) == before


def test_a_read_only_store_refuses_writes(quant_only_catalog):
    store = DataCatalogStore(quant_only_catalog, read_only=True)
    with pytest.raises(sqlite3.OperationalError):
        with store.session() as conn:
            conn.execute("CREATE TABLE intruder (x)")
    assert "intruder" not in _tables(quant_only_catalog)
