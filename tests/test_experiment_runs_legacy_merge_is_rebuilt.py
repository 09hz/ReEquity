"""One physical ``experiment_runs`` table, one logical model.

Two packages used to create a table called ``experiment_runs`` in the SAME
SQLite file: ``services/data_catalog/storage.py`` (``run_id`` PK, ``run_type``,
``symbol``, ``strategy_family``, ``completed_at``, ``metrics_json``,
``metadata_json``) and ``services/quant_schema/migrations.py`` (``experiment_id``
PK, ``module``, ``status``, ``finished_at``, ``config_json``, ``notes``).
Whichever migrated first won the name; the other one ALTERed its columns in on
top. The data_catalog creator is gone (bd ReEquity-5ut.9) but real catalogs
still hold the MERGED physical table, and quant_schema coped with it by running
a lossy column-to-column backfill on EVERY migrate — a second logical model
living inside the first, which is AGENTS.md rule 6.

These tests pin the replacement: a ONE-TIME, IDEMPOTENT rebuild that turns a
merged table into exactly the typed one, with no silent data loss.

Legacy-only values that have no typed home (``symbol``, ``strategy_family``,
``metrics_json``, and any legacy value the alias mapping could not consume)
are carried into ``config_json`` under ``_legacy_columns`` rather than dropped.
"""

from __future__ import annotations

import hashlib
import json
import sqlite3
from pathlib import Path

import pytest

#: The merged physical shape found in the owner's real catalog on 2026-12-27:
#: the data_catalog table with the quant_schema columns ALTERed in after it.
LEGACY_MERGED_COLUMNS = [
    "run_id",
    "artifact_id",
    "run_type",
    "symbol",
    "strategy_family",
    "started_at",
    "completed_at",
    "metrics_json",
    "metadata_json",
    "experiment_id",
    "module",
    "experiment_name",
    "status",
    "finished_at",
    "config_json",
    "notes",
    "created_at",
]

#: Exactly the typed model. Nothing more, nothing less.
TYPED_COLUMNS = {
    "experiment_id",
    "module",
    "experiment_name",
    "status",
    "started_at",
    "finished_at",
    "config_json",
    "notes",
    "artifact_id",
    "created_at",
}


def _catalog_path(root: Path) -> Path:
    return root / "Live" / "data" / "catalog" / "data_catalog.sqlite"


@pytest.fixture
def isolated_db_env(monkeypatch: pytest.MonkeyPatch) -> None:
    """Pin the catalog location to the tmp repo root, as other tests do."""
    monkeypatch.delenv("ALGOTRADER_SQLITE_DB_PATH", raising=False)
    monkeypatch.delenv("ALGOTRADER_DB_BACKEND", raising=False)
    monkeypatch.delenv("ALGOTRADER_DATABASE_URL", raising=False)


def _make_legacy_catalog(root: Path) -> Path:
    """A catalog whose ``experiment_runs`` has the merged shape, with 5 rows."""
    path = _catalog_path(root)
    path.parent.mkdir(parents=True, exist_ok=True)
    columns = ", ".join(
        f"{name} TEXT PRIMARY KEY" if name == "run_id" else f"{name} TEXT"
        for name in LEGACY_MERGED_COLUMNS
    )
    rows = [
        # 1. legacy-only: every typed column NULL.
        {
            "run_id": "legacy-1",
            "artifact_id": "art/legacy-1.json",
            "run_type": "research_loop",
            "symbol": "AAPL",
            "strategy_family": "momentum",
            "started_at": "2026-01-01T00:00:00Z",
            "completed_at": "2026-01-02T00:00:00Z",
            "metrics_json": json.dumps({"sharpe": 1.5}),
            "metadata_json": json.dumps({"theme": "ai"}),
        },
        # 2. both halves filled: the typed values must win, the legacy-only
        #    ones must still survive somewhere.
        {
            "run_id": "both-1",
            "experiment_id": "both-1",
            "artifact_id": "art/both-1.json",
            "run_type": "research_loop",
            "symbol": "MSFT",
            "metrics_json": json.dumps({"sharpe": 2.0}),
            "module": "auto_lab_theme",
            "experiment_name": "Auto Lab Theme: cloud",
            "status": "PASS",
            "started_at": "2026-02-01T00:00:00Z",
            "finished_at": "2026-02-01T01:00:00Z",
            "config_json": json.dumps({"theme": "cloud"}),
            "notes": "kept",
            "created_at": "2026-02-01T00:00:00Z",
        },
        # 3. typed-only: written by quant_schema into the merged table.
        {
            "experiment_id": "typed-1",
            "module": "auto_lab_theme",
            "status": "PASS",
            "created_at": "2026-03-01T00:00:00Z",
            # Every row in the owner's real catalog looks like this: the
            # legacy JSON columns exist but are empty.
            "metrics_json": "{}",
            "metadata_json": "{}",
        },
        # 4. neither id: the row still has to land somewhere addressable.
        {
            "run_type": "orphan",
            "started_at": "2026-04-01T00:00:00Z",
        },
        # 5. its typed id collides with row 1's derived id.
        {
            "experiment_id": "legacy-1",
            "module": "collider",
            "created_at": "2026-05-01T00:00:00Z",
        },
    ]
    conn = sqlite3.connect(path)
    try:
        conn.execute(f"CREATE TABLE experiment_runs ({columns})")
        for row in rows:
            names = list(row)
            conn.execute(
                f"INSERT INTO experiment_runs ({', '.join(names)}) "
                f"VALUES ({', '.join('?' for _ in names)})",
                [row[name] for name in names],
            )
        conn.commit()
    finally:
        conn.close()
    return path


def _migrate(path: Path) -> None:
    from services.quant_schema.migrations import migrate_quant_schema

    conn = sqlite3.connect(path)
    conn.row_factory = sqlite3.Row
    try:
        migrate_quant_schema(conn)
    finally:
        conn.close()


def _columns(path: Path, table: str = "experiment_runs") -> set[str]:
    conn = sqlite3.connect(path)
    try:
        return {str(row[1]) for row in conn.execute(f'PRAGMA table_info("{table}")')}
    finally:
        conn.close()


def _rows(path: Path) -> list[dict]:
    conn = sqlite3.connect(path)
    conn.row_factory = sqlite3.Row
    try:
        return [
            {k: row[k] for k in row.keys()}
            for row in conn.execute("SELECT * FROM experiment_runs ORDER BY experiment_id")
        ]
    finally:
        conn.close()


def _by_id(path: Path) -> dict[str, dict]:
    return {str(row["experiment_id"]): row for row in _rows(path)}


def _config(row: dict) -> dict:
    raw = row.get("config_json")
    assert raw, f"row {row.get('experiment_id')!r} lost its config_json"
    return json.loads(raw)


class TestLegacyMergedTableIsRebuilt:
    def test_the_rebuilt_table_has_exactly_the_typed_columns(self, tmp_path: Path) -> None:
        path = _make_legacy_catalog(tmp_path)
        _migrate(path)
        assert _columns(path) == TYPED_COLUMNS

    def test_no_row_is_lost(self, tmp_path: Path) -> None:
        path = _make_legacy_catalog(tmp_path)
        _migrate(path)
        assert len(_rows(path)) == 5

    def test_every_experiment_id_is_present_and_unique(self, tmp_path: Path) -> None:
        path = _make_legacy_catalog(tmp_path)
        _migrate(path)
        ids = [row["experiment_id"] for row in _rows(path)]
        assert all(i not in (None, "") for i in ids), ids
        assert len(set(ids)) == len(ids), ids

    def test_legacy_values_are_mapped_into_their_typed_columns(self, tmp_path: Path) -> None:
        path = _make_legacy_catalog(tmp_path)
        _migrate(path)
        row = _by_id(path)["legacy-1"]
        assert row["module"] == "research_loop"  # run_type
        assert row["finished_at"] == "2026-01-02T00:00:00Z"  # completed_at
        assert row["created_at"] == "2026-01-01T00:00:00Z"  # started_at
        assert row["started_at"] == "2026-01-01T00:00:00Z"
        assert row["artifact_id"] == "art/legacy-1.json"
        assert _config(row)["theme"] == "ai"  # metadata_json

    def test_typed_values_win_where_both_halves_are_filled(self, tmp_path: Path) -> None:
        path = _make_legacy_catalog(tmp_path)
        _migrate(path)
        row = _by_id(path)["both-1"]
        assert row["module"] == "auto_lab_theme"
        assert row["finished_at"] == "2026-02-01T01:00:00Z"
        assert row["notes"] == "kept"
        assert _config(row)["theme"] == "cloud"

    def test_legacy_only_values_are_preserved_in_config_json(self, tmp_path: Path) -> None:
        """symbol / strategy_family / metrics_json have no typed home."""
        path = _make_legacy_catalog(tmp_path)
        _migrate(path)
        rows = _by_id(path)

        legacy = _config(rows["legacy-1"])["_legacy_columns"]
        assert legacy["symbol"] == "AAPL"
        assert legacy["strategy_family"] == "momentum"
        assert json.loads(legacy["metrics_json"])["sharpe"] == 1.5

        both = _config(rows["both-1"])["_legacy_columns"]
        assert both["symbol"] == "MSFT"
        assert json.loads(both["metrics_json"])["sharpe"] == 2.0

    def test_an_empty_legacy_json_column_is_not_parked_as_data(self, tmp_path: Path) -> None:
        """Preserving data is not the same as preserving "{}"."""
        path = _make_legacy_catalog(tmp_path)
        _migrate(path)
        row = _by_id(path)["typed-1"]
        assert row["config_json"] in (None, ""), (
            "a row whose only legacy values were empty JSON literals should "
            f"keep its untouched config_json, got {row['config_json']!r}"
        )

    def test_a_row_with_no_derivable_id_is_kept_and_marked(self, tmp_path: Path) -> None:
        path = _make_legacy_catalog(tmp_path)
        _migrate(path)
        orphans = [
            row for row in _rows(path) if str(row["experiment_id"]).startswith("legacy-row-")
        ]
        assert len(orphans) == 1, [row["experiment_id"] for row in _rows(path)]
        row = orphans[0]
        assert row["module"] == "orphan"
        assert _config(row)["_legacy_experiment_id"] == "synthesized-from-rowid"

    def test_a_colliding_id_is_kept_under_a_distinct_id(self, tmp_path: Path) -> None:
        path = _make_legacy_catalog(tmp_path)
        _migrate(path)
        colliders = [row for row in _rows(path) if row["module"] == "collider"]
        assert len(colliders) == 1
        row = colliders[0]
        assert row["experiment_id"] != "legacy-1"
        assert row["experiment_id"].startswith("legacy-1")
        assert _config(row)["_legacy_experiment_id"] == "deduplicated"

    def test_the_unique_index_is_recreated(self, tmp_path: Path) -> None:
        path = _make_legacy_catalog(tmp_path)
        _migrate(path)
        conn = sqlite3.connect(path)
        try:
            names = {
                str(row[0])
                for row in conn.execute(
                    "SELECT name FROM sqlite_master WHERE type='index' "
                    "AND tbl_name='experiment_runs'"
                )
            }
        finally:
            conn.close()
        assert "idx_experiment_runs_experiment_id" in names


class TestTheRebuildIsIdempotent:
    def test_a_second_migrate_changes_nothing(self, tmp_path: Path) -> None:
        path = _make_legacy_catalog(tmp_path)
        _migrate(path)
        before_columns = _columns(path)
        before_rows = _rows(path)

        _migrate(path)

        assert _columns(path) == before_columns
        assert _rows(path) == before_rows

    def test_migrating_a_fresh_database_twice_is_stable(self, tmp_path: Path) -> None:
        path = _catalog_path(tmp_path)
        path.parent.mkdir(parents=True, exist_ok=True)
        _migrate(path)
        conn = sqlite3.connect(path)
        try:
            conn.execute(
                "INSERT INTO experiment_runs (experiment_id, module, created_at) "
                "VALUES ('fresh-1', 'auto_lab_theme', '2026-06-01T00:00:00Z')"
            )
            conn.commit()
        finally:
            conn.close()
        digest = hashlib.md5(path.read_bytes()).hexdigest()

        _migrate(path)

        assert _columns(path) == TYPED_COLUMNS
        assert [row["experiment_id"] for row in _rows(path)] == ["fresh-1"]
        assert hashlib.md5(path.read_bytes()).hexdigest() == digest, (
            "migrating an already-typed table rewrote the file"
        )


class TestTheExperimentsScreenStillListsTheRows:
    def test_list_runs_shows_every_rebuilt_experiment(
        self, tmp_path: Path, isolated_db_env: None
    ) -> None:
        from services.experiments.queries import list_runs

        path = _make_legacy_catalog(tmp_path)
        _migrate(path)

        result = list_runs(repo_root=str(tmp_path), kind="experiment", limit=50)

        assert not result["errors"], result["errors"]
        listed = {run["run_id"] for run in result["runs"]}
        assert len(listed) == 5, listed
        assert {"legacy-1", "both-1", "typed-1"} <= listed
        # Every row is openable: a key needs a non-empty id column.
        assert all(run["key"] for run in result["runs"])
        modules = {run["module"] for run in result["runs"]}
        assert {"research_loop", "auto_lab_theme", "orphan", "collider"} <= modules
