"""The typed schema's relationships are real FOREIGN KEY constraints.

Every SQLite connection sets ``PRAGMA foreign_keys = ON``
(services/database/backend.py), but until bd ReEquity-e9s.2 not one REFERENCES
clause existed, so the pragma implied a guarantee that did not exist and an
orphaned strategy_run was silently insertable.

Pinned here:

* a fresh catalog gets the constraints straight from CREATE TABLE;
* with enforcement on, an orphan child is rejected and deleting a parent that
  still has children is rejected (ON DELETE RESTRICT);
* an existing catalog is rebuilt ONCE, keeping every row, index and value;
* a table holding an orphan is refused -- reported, logged, left untouched --
  rather than losing the row to get a constraint;
* a second migrate is a no-op;
* artifact_id is deliberately NOT a foreign key (see migrations.py for why).

All on temp-dir SQLite files.
"""

from __future__ import annotations

import logging
import sqlite3
from pathlib import Path

import pytest

from services.database.backend import DatabaseConnection
from services.quant_schema.migrations import (
    QUANT_FOREIGN_KEYS,
    QUANT_TABLES,
    _required_columns,
    migrate_quant_schema,
)


def _connect(path: Path) -> sqlite3.Connection:
    conn = sqlite3.connect(path)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


def _foreign_keys(conn: sqlite3.Connection, table: str) -> set[tuple[str, str, str, str]]:
    return {
        (row["from"], row["table"], row["to"], row["on_delete"])
        for row in conn.execute(f'PRAGMA foreign_key_list("{table}")')
    }


def _legacy_ddl(table: str) -> str:
    """The pre-e9s.2 DDL: same columns, first one the key, no REFERENCES."""
    columns = _required_columns()[table]
    first = next(iter(columns))
    body = ", ".join(
        f"{name} {kind}{' PRIMARY KEY' if name == first else ''}" for name, kind in columns.items()
    )
    return f"CREATE TABLE {table} ({body})"


def _create_legacy_catalog(path: Path) -> sqlite3.Connection:
    conn = _connect(path)
    for table in QUANT_TABLES:
        conn.execute(_legacy_ddl(table))
    conn.execute("CREATE INDEX idx_strategy_runs_symbol ON strategy_runs(symbol)")
    conn.execute("CREATE INDEX idx_custom_backtest_status ON backtest_runs(status)")
    conn.execute(
        "INSERT INTO experiment_runs (experiment_id, module, artifact_id) VALUES "
        "('exp_1', 'theme', 'aaaaaaaaaaaaaaaaaaaaaaaa'), "
        "('exp_2', 'research_loop', '/abs/path/to/report.json')"
    )
    conn.execute(
        "INSERT INTO strategy_runs (strategy_run_id, experiment_id, artifact_id, strategy_name, "
        "parameters_json, signal_count) VALUES "
        "('strat_1', 'exp_1', 'not-in-any-registry', 'Momentum', '{\"lookback\": 20}', 7), "
        "('strat_2', 'exp_2', '/abs/path/to/report.json', 'Reversion', NULL, NULL), "
        "('strat_3', NULL, NULL, 'Unattached', NULL, NULL)"
    )
    conn.execute(
        "INSERT INTO backtest_runs (backtest_run_id, strategy_run_id, experiment_id, symbol, "
        "strategy_name, sharpe, trade_count, status) VALUES "
        "('bt_1', 'strat_1', 'exp_1', 'NVDA', 'Momentum', 1.25, 12, 'PASS'), "
        "('bt_2', 'strat_1', 'exp_1', 'AMD', 'Momentum', -0.5, 3, 'FAIL'), "
        "('bt_3', 'strat_2', 'exp_2', 'TSM', 'Reversion', NULL, NULL, NULL)"
    )
    conn.execute(
        "INSERT INTO walk_forward_runs (walk_forward_run_id, experiment_id, symbol, strategy_name, "
        "window_count) VALUES ('wf_1', 'exp_1', 'NVDA', 'Momentum', 4)"
    )
    conn.execute(
        "INSERT INTO universe_runs (universe_run_id, experiment_id, universe_name, symbols_json) "
        "VALUES ('uni_1', 'exp_2', 'AI', '[\"NVDA\", \"AMD\"]')"
    )
    conn.execute(
        "INSERT INTO data_quality_events (event_id, artifact_id, dataset_name, severity, "
        "event_type, message) VALUES ('dq_1', '/abs/path/to/report.json', 'bars', 'warn', "
        "'gap', 'missing bars')"
    )
    conn.commit()
    return conn


def _all_rows(conn: sqlite3.Connection) -> dict[str, list[tuple]]:
    return {
        table: [tuple(row) for row in conn.execute(f'SELECT * FROM "{table}" ORDER BY 1')]
        for table in QUANT_TABLES
    }


def _schema(conn: sqlite3.Connection) -> list[tuple]:
    return [
        tuple(row)
        for row in conn.execute("SELECT type, name, tbl_name, sql FROM sqlite_master ORDER BY name")
    ]


@pytest.fixture
def db_path(tmp_path: Path) -> Path:
    return tmp_path / "catalog.sqlite"


def _expected(table: str) -> set[tuple[str, str, str, str]]:
    return {(column, parent, key, "RESTRICT") for column, parent, key in QUANT_FOREIGN_KEYS[table]}


# --------------------------------------------------------------------------- fresh


def test_fresh_schema_declares_every_foreign_key(db_path):
    conn = _connect(db_path)
    report = migrate_quant_schema(DatabaseConnection(conn=conn))

    assert set(QUANT_FOREIGN_KEYS) == {
        "strategy_runs",
        "backtest_runs",
        "walk_forward_runs",
        "universe_runs",
    }
    for table in QUANT_FOREIGN_KEYS:
        assert _foreign_keys(conn, table) == _expected(table), table
    assert ("strategy_run_id", "strategy_runs", "strategy_run_id", "RESTRICT") in _foreign_keys(
        conn, "backtest_runs"
    )
    # Straight from CREATE TABLE: nothing needed rebuilding.
    assert set(report.values()) == {"already declared"}


def test_artifact_id_is_not_a_foreign_key_anywhere(db_path):
    """No single registry owns these ids; see the comment in migrations.py."""
    conn = _connect(db_path)
    migrate_quant_schema(DatabaseConnection(conn=conn))
    for table in QUANT_TABLES:
        columns = {fk[0] for fk in _foreign_keys(conn, table)}
        assert "artifact_id" not in columns, table


def test_orphan_child_is_rejected_with_enforcement_on(db_path):
    conn = _connect(db_path)
    migrate_quant_schema(DatabaseConnection(conn=conn))
    conn.execute("INSERT INTO experiment_runs (experiment_id) VALUES ('exp_1')")
    conn.execute(
        "INSERT INTO strategy_runs (strategy_run_id, experiment_id) VALUES ('strat_1', 'exp_1')"
    )

    with pytest.raises(sqlite3.IntegrityError, match="FOREIGN KEY"):
        conn.execute(
            "INSERT INTO strategy_runs (strategy_run_id, experiment_id) VALUES ('s', 'exp_missing')"
        )
    with pytest.raises(sqlite3.IntegrityError, match="FOREIGN KEY"):
        conn.execute(
            "INSERT INTO backtest_runs (backtest_run_id, strategy_run_id, experiment_id) "
            "VALUES ('bt', 'strat_missing', 'exp_1')"
        )
    for table, key in (
        ("walk_forward_runs", "walk_forward_run_id"),
        ("universe_runs", "universe_run_id"),
    ):
        with pytest.raises(sqlite3.IntegrityError, match="FOREIGN KEY"):
            conn.execute(f"INSERT INTO {table} ({key}, experiment_id) VALUES ('x', 'exp_missing')")
    # The links stay optional: a NULL reference is not an orphan.
    conn.execute("INSERT INTO strategy_runs (strategy_run_id, experiment_id) VALUES ('s0', NULL)")


def test_deleting_a_parent_with_children_is_refused(db_path):
    """ON DELETE RESTRICT: nothing in the app deletes runs, so a hand-run
    delete must fail loudly rather than cascade research results away."""
    conn = _connect(db_path)
    migrate_quant_schema(DatabaseConnection(conn=conn))
    conn.execute("INSERT INTO experiment_runs (experiment_id) VALUES ('exp_1')")
    conn.execute(
        "INSERT INTO strategy_runs (strategy_run_id, experiment_id) VALUES ('strat_1', 'exp_1')"
    )
    conn.execute(
        "INSERT INTO backtest_runs (backtest_run_id, strategy_run_id, experiment_id) "
        "VALUES ('bt_1', 'strat_1', 'exp_1')"
    )
    conn.commit()

    with pytest.raises(sqlite3.IntegrityError, match="FOREIGN KEY"):
        conn.execute("DELETE FROM experiment_runs WHERE experiment_id = 'exp_1'")
    with pytest.raises(sqlite3.IntegrityError, match="FOREIGN KEY"):
        conn.execute("DELETE FROM strategy_runs WHERE strategy_run_id = 'strat_1'")
    assert conn.execute("SELECT COUNT(*) FROM backtest_runs").fetchone()[0] == 1


# --------------------------------------------------------------------------- legacy


def test_legacy_catalog_is_rebuilt_keeping_every_row(db_path):
    conn = _create_legacy_catalog(db_path)
    before = _all_rows(conn)
    for table in QUANT_FOREIGN_KEYS:
        assert _foreign_keys(conn, table) == set()

    report = migrate_quant_schema(DatabaseConnection(conn=conn))

    assert all(outcome.startswith("declared") for outcome in report.values()), report
    assert report["backtest_runs"] == "declared: 3 row(s) kept"
    assert _all_rows(conn) == before
    for table in QUANT_FOREIGN_KEYS:
        assert _foreign_keys(conn, table) == _expected(table), table
    indexes = {row[0] for row in conn.execute("SELECT name FROM sqlite_master WHERE type='index'")}
    # Canonical and non-canonical indexes alike survive the rebuild.
    assert {"idx_strategy_runs_symbol", "idx_custom_backtest_status"} <= indexes
    assert not [
        row[0] for row in conn.execute("SELECT name FROM sqlite_master WHERE name LIKE '%rebuild%'")
    ]
    assert conn.execute("PRAGMA foreign_key_check").fetchall() == []
    # Enforcement is back on for the caller.
    assert conn.execute("PRAGMA foreign_keys").fetchone()[0] == 1
    with pytest.raises(sqlite3.IntegrityError, match="FOREIGN KEY"):
        conn.execute(
            "INSERT INTO strategy_runs (strategy_run_id, experiment_id) VALUES ('s', 'nope')"
        )


def test_legacy_table_with_an_orphan_is_left_untouched_and_reported(db_path, caplog):
    conn = _create_legacy_catalog(db_path)
    conn.execute(
        "INSERT INTO backtest_runs (backtest_run_id, strategy_run_id, experiment_id) "
        "VALUES ('bt_orphan', 'strat_gone', 'exp_1')"
    )
    conn.commit()
    before_rows = _all_rows(conn)
    backtest_ddl = conn.execute(
        "SELECT sql FROM sqlite_master WHERE name = 'backtest_runs'"
    ).fetchone()[0]

    with caplog.at_level(logging.WARNING, logger="services.quant_schema.migrations"):
        report = migrate_quant_schema(DatabaseConnection(conn=conn))

    assert report["backtest_runs"].startswith("refused"), report
    assert (
        "1 row(s) backtest_runs.strategy_run_id -> strategy_runs.strategy_run_id"
        in report["backtest_runs"]
    )
    assert any(
        "backtest_runs" in r.getMessage() and "refused" in r.getMessage() for r in caplog.records
    )
    # Untouched: same DDL, no constraint, every row including the orphan.
    assert (
        conn.execute("SELECT sql FROM sqlite_master WHERE name = 'backtest_runs'").fetchone()[0]
        == backtest_ddl
    )
    assert _foreign_keys(conn, "backtest_runs") == set()
    assert _all_rows(conn) == before_rows
    # Refusal is per table: the clean ones still got their constraints.
    for table in ("strategy_runs", "walk_forward_runs", "universe_runs"):
        assert report[table].startswith("declared"), report
        assert _foreign_keys(conn, table) == _expected(table)


def test_legacy_table_with_an_unknown_column_is_refused(db_path):
    conn = _create_legacy_catalog(db_path)
    conn.execute("ALTER TABLE universe_runs ADD COLUMN hand_added TEXT")
    conn.execute("UPDATE universe_runs SET hand_added = 'keep me'")
    conn.commit()

    report = migrate_quant_schema(DatabaseConnection(conn=conn))

    assert report["universe_runs"].startswith("refused"), report
    assert "hand_added" in report["universe_runs"]
    assert conn.execute("SELECT hand_added FROM universe_runs").fetchone()[0] == "keep me"
    assert _foreign_keys(conn, "universe_runs") == set()


def test_merged_experiment_runs_rebuild_survives_declared_children(db_path):
    """The e9s.4 rebuild drops experiment_runs. With children that already
    carry a constraint, that drop is an implicit DELETE an enforced FK rejects;
    migrate must suspend enforcement for it and keep the children intact."""
    from services.quant_schema.migrations import _table_ddl

    setup = sqlite3.connect(db_path)  # enforcement off while building the fixture
    setup.execute(
        "CREATE TABLE experiment_runs (run_id TEXT PRIMARY KEY, run_type TEXT, "
        "metadata_json TEXT, experiment_id TEXT, module TEXT, experiment_name TEXT, "
        "status TEXT, started_at TEXT, finished_at TEXT, config_json TEXT, notes TEXT, "
        "artifact_id TEXT, created_at TEXT)"
    )
    setup.execute(_table_ddl("strategy_runs"))
    # Real merged catalogs carried this index (migrate created it), which is
    # what makes experiment_id a valid parent key for the declared child.
    setup.execute(
        "CREATE UNIQUE INDEX idx_experiment_runs_experiment_id ON experiment_runs(experiment_id)"
    )
    setup.execute(
        "INSERT INTO experiment_runs (run_id, run_type, experiment_id) VALUES ('exp_1', 'theme', 'exp_1')"
    )
    setup.execute(
        "INSERT INTO strategy_runs (strategy_run_id, experiment_id) VALUES ('strat_1', 'exp_1')"
    )
    setup.commit()
    setup.close()

    conn = _connect(db_path)
    migrate_quant_schema(DatabaseConnection(conn=conn))

    assert "run_id" not in {row[1] for row in conn.execute("PRAGMA table_info(experiment_runs)")}
    assert [tuple(r) for r in conn.execute("SELECT experiment_id FROM strategy_runs")] == [
        ("exp_1",)
    ]
    assert conn.execute("PRAGMA foreign_key_check").fetchall() == []
    assert _foreign_keys(conn, "strategy_runs") == _expected("strategy_runs")


def test_refused_parent_is_declared_later_under_its_declared_children(db_path):
    """strategy_runs refused (orphan) while backtest_runs got its constraint
    pointing at strategy_runs. Once the orphan's parent exists, the next
    migrate must rebuild strategy_runs even though it is now a referenced
    table -- dropping it is only possible with enforcement suspended."""
    conn = _create_legacy_catalog(db_path)
    conn.execute(
        "INSERT INTO strategy_runs (strategy_run_id, experiment_id) VALUES ('strat_x', 'exp_late')"
    )
    conn.commit()
    first = migrate_quant_schema(DatabaseConnection(conn=conn))
    assert first["strategy_runs"].startswith("refused"), first
    assert first["backtest_runs"].startswith("declared"), first

    conn.execute("INSERT INTO experiment_runs (experiment_id) VALUES ('exp_late')")
    conn.commit()
    rows = _all_rows(conn)
    second = migrate_quant_schema(DatabaseConnection(conn=conn))

    assert second["strategy_runs"] == "declared: 4 row(s) kept", second
    assert _all_rows(conn) == rows
    assert _foreign_keys(conn, "strategy_runs") == _expected("strategy_runs")
    assert conn.execute("PRAGMA foreign_key_check").fetchall() == []


def test_second_migrate_is_a_no_op(db_path):
    conn = _create_legacy_catalog(db_path)
    migrate_quant_schema(DatabaseConnection(conn=conn))
    schema = _schema(conn)
    rows = _all_rows(conn)

    report = migrate_quant_schema(DatabaseConnection(conn=conn))

    assert set(report.values()) == {"already declared"}
    assert _schema(conn) == schema
    assert _all_rows(conn) == rows


def test_open_transaction_defers_instead_of_rebuilding(db_path):
    """PRAGMA foreign_keys cannot change inside a transaction, so the rebuild
    must not run there -- dropping a referenced table would fail or be unsafe."""
    conn = _create_legacy_catalog(db_path)
    conn.execute("UPDATE symbols SET name = name")  # opens an implicit transaction
    assert conn.in_transaction
    tables = [row for row in _schema(conn) if row[0] == "table"]

    report = migrate_quant_schema(DatabaseConnection(conn=conn))

    assert all(outcome.startswith("deferred") for outcome in report.values()), report
    assert [row for row in _schema(conn) if row[0] == "table"] == tables
    # The next migrate on a clean connection completes the job.
    report = migrate_quant_schema(DatabaseConnection(conn=conn))
    assert all(outcome.startswith("declared") for outcome in report.values()), report
