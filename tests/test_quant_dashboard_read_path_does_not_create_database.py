"""The Quant Dashboard read path must not create the database it reads.

``load_quant_dashboard()`` is a screen loader: it answers "what research has
run?" and renders counts. It is a READ. Yet it used to bring the catalog file
into existence as a side effect, because ``sqlite3.connect(path)`` creates the
file when it is absent.

WHY THAT IS NOT COSMETIC — it defeats a safety guard one layer away.
``services/data_catalog/data_library_self_test.py`` refuses to touch the real
catalog unless it already exists, so that an absent catalog STAYS absent. A
zero-byte file satisfies ``Path.exists()``. So once the dashboard had been
opened once on a fresh install, that guard would happily open the empty file,
run its schema DDL, and manufacture the nine-table catalog the guard existed to
prevent. See bd ReEquity-bx7 and bd ReEquity-34h.

The fix is to open SQLite read-only (``mode=ro``) on read paths, which raises
instead of creating. These tests pin the three behaviours that matters:

1. reading a repo with no catalog leaves the disk untouched;
2. it degrades to an honest WARN payload rather than a traceback or a
   reassuring screen of zeroes;
3. a catalog that DOES exist is still read normally.
"""
from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest


def _catalog_path(root: Path) -> Path:
    """Where load_database_config() expects a repo's SQLite catalog to live."""
    return root / "Live" / "data" / "catalog" / "data_catalog.sqlite"


def _files_under(root: Path) -> set[Path]:
    return {p for p in root.rglob("*") if p.is_file()}


@pytest.fixture
def isolated_db_env(monkeypatch: pytest.MonkeyPatch) -> None:
    """Make the catalog location depend only on repo_root.

    ``load_database_config`` prefers ALGOTRADER_SQLITE_DB_PATH over the
    repo-relative default, which would silently aim these tests at something
    other than the tmp_path repo we are asserting about. The other two
    variables are no longer read; clearing them keeps ambient shells inert.
    """
    monkeypatch.delenv("ALGOTRADER_SQLITE_DB_PATH", raising=False)
    monkeypatch.delenv("ALGOTRADER_DB_BACKEND", raising=False)
    monkeypatch.delenv("ALGOTRADER_DATABASE_URL", raising=False)


class TestReadPathCreatesNothing:
    def test_loading_a_repo_with_no_catalog_writes_nothing_to_disk(
        self, tmp_path: Path, isolated_db_env: None
    ) -> None:
        """THE regression. A read must not create the database file."""
        from services.quant_dashboard.queries import load_quant_dashboard

        before = _files_under(tmp_path)

        load_quant_dashboard(repo_root=str(tmp_path), backend="sqlite", limit=5)

        created = sorted(str(p.relative_to(tmp_path)) for p in _files_under(tmp_path) - before)
        assert not created, (
            "load_quant_dashboard created files while READING: "
            f"{created}. A read path must not bring the catalog into existence "
            "(bd ReEquity-bx7) — a zero-byte catalog defeats the "
            "data_library_self_test existence guard."
        )
        assert not _catalog_path(tmp_path).exists()

    def test_loading_a_repo_with_no_catalog_does_not_raise(
        self, tmp_path: Path, isolated_db_env: None
    ) -> None:
        """Opening read-only must not turn a missing DB into a crashed screen."""
        from services.quant_dashboard.queries import load_quant_dashboard

        payload = load_quant_dashboard(repo_root=str(tmp_path), backend="sqlite", limit=5)

        assert payload is not None
        assert payload.backend == "sqlite"

    def test_a_missing_catalog_is_reported_honestly(
        self, tmp_path: Path, isolated_db_env: None
    ) -> None:
        """Not a silent empty success, and not a traceback dump."""
        from services.quant_dashboard.queries import MISSING_TABLE, load_quant_dashboard
        from services.quant_schema.migrations import QUANT_TABLES

        payload = load_quant_dashboard(repo_root=str(tmp_path), backend="sqlite", limit=5)

        # PASS would be a lie; FAIL is reserved for unexpected connection
        # errors and carries a traceback.
        assert payload.status in {"WARN", "ERROR"}, (
            f"missing catalog reported as status={payload.status!r}; expected an "
            "honest WARN/ERROR, matching how missing TABLES already degrade"
        )
        assert payload.errors, "a missing database must be explained in errors"

        joined = "\n".join(payload.errors)
        assert "Traceback (most recent call last)" not in joined, (
            "a missing database is an expected condition on a fresh install, "
            f"not an internal error to dump a traceback for:\n{joined}"
        )

        # Every count must read as MISSING, never 0 — the user has to be able to
        # tell "no research has run" from "there is no schema".
        assert all(payload.counts[t] == MISSING_TABLE for t in QUANT_TABLES), (
            f"counts should all be MISSING_TABLE ({MISSING_TABLE}), got {payload.counts}"
        )
        assert all(rows == [] for rows in payload.sections.values())


class TestExistingDatabaseIsStillRead:
    def test_an_existing_catalog_is_read_normally(
        self, tmp_path: Path, isolated_db_env: None
    ) -> None:
        """Read-only must not mean read-nothing: real rows still come back."""
        from services.quant_dashboard.queries import load_quant_dashboard

        catalog = _catalog_path(tmp_path)
        catalog.parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(catalog)
        try:
            conn.execute(
                "CREATE TABLE experiment_runs (id INTEGER PRIMARY KEY, created_at TEXT)"
            )
            conn.executemany(
                "INSERT INTO experiment_runs (id, created_at) VALUES (?, ?)",
                [(1, "2026-01-01"), (2, "2026-01-02")],
            )
            conn.commit()
        finally:
            conn.close()

        payload = load_quant_dashboard(repo_root=str(tmp_path), backend="sqlite", limit=5)

        assert payload.counts["experiment_runs"] == 2, payload.errors
        assert len(payload.sections["recent_experiments"]) == 2
        # Newest first, per SECTION_SPECS ordering.
        assert payload.sections["recent_experiments"][0]["created_at"] == "2026-01-02"

    def test_reading_an_existing_catalog_does_not_modify_it(
        self, tmp_path: Path, isolated_db_env: None
    ) -> None:
        """A read-only open must leave the file byte-identical."""
        from services.quant_dashboard.queries import load_quant_dashboard

        catalog = _catalog_path(tmp_path)
        catalog.parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(catalog)
        try:
            conn.execute("CREATE TABLE symbols (symbol TEXT PRIMARY KEY)")
            conn.execute("INSERT INTO symbols (symbol) VALUES ('AAPL')")
            conn.commit()
        finally:
            conn.close()

        before = catalog.read_bytes()

        load_quant_dashboard(repo_root=str(tmp_path), backend="sqlite", limit=5)

        assert catalog.read_bytes() == before, (
            "reading the dashboard mutated the catalog file"
        )
