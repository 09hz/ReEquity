"""The typed quant schema: who writes it, and what the dashboard claims.

bd ReEquity-e9s.1. Audited by execution on 2026-11-28. Of the ten typed
tables, SIX have a live producer and FOUR have no writer of any kind:

    live producer      experiment_runs, strategy_runs, walk_forward_runs,
                       universe_runs, backtest_runs, data_quality_events
    no writer at all   symbols, feature_snapshots, risk_snapshots,
                       model_candidates

The bead carried a correction claiming the schema did have producers via the
appended "v24.6 direct producer wiring" blocks in StrategyEngine.py and
BackTestEngine.py. Those blocks were DELETED under bd ReEquity-0ih.9, so that
reasoning is stale — but the conclusion survives for a different reason the
note missed: ``services/research_loop/orchestrator.py`` writes six tables with
its OWN raw SQL, independently of ``repository.py``.

This file covers two things that are fixable without an owner decision:

1. The dead producer-wiring modules, which had zero callers.
2. ``_count_table`` reporting a MISSING table as ``0``, visually identical to
   an existing-but-empty table. All ten tables are currently empty, so the
   ambiguity is invisible today and would appear exactly when it matters most
   — on a fresh install where the migration has never run.
"""
from __future__ import annotations

import sqlite3

import pytest

from services.quant_dashboard.queries import MISSING_TABLE, _count_table


# ---------------------------------------------------------------------------
# Dead producer-wiring modules
# ---------------------------------------------------------------------------


def test_dead_producer_wiring_modules_are_gone(repo_root):
    """``direct_producer_wiring`` and ``producer_runtime`` had zero callers.

    Verified before deletion: the only reference to ``direct_producer_wiring``
    was its own re-export in ``quant_schema/__init__.py``, and the only
    reference to ``producer_runtime`` was ``direct_producer_wiring.py``
    importing it. Everything else naming them was a comment or a test matching
    the string.

    They are the remains of the import-time monkey-patching mechanism this
    project removed. AGENTS.md rule 4: shipping a module nothing imports is
    not progress, and rule 6 forbids keeping a second mechanism around.
    """
    for name in ("direct_producer_wiring.py", "producer_runtime.py"):
        path = repo_root / "Live" / "services" / "quant_schema" / name
        assert not path.exists(), (
            f"{name} is back. It is the import-time wiring mechanism that "
            f"produced 102 phantom artifacts (bd ReEquity-0ih.9). Capture "
            f"belongs in the orchestration layer via capture_api."
        )


def test_quant_schema_package_does_not_reexport_the_dead_wiring():
    """The re-export was the module's only reference; it must go too."""
    import services.quant_schema as quant_schema

    assert not hasattr(quant_schema, "install_direct_producer_wiring")


def test_no_module_imports_the_dead_wiring(repo_root):
    """Static guard: catches a reintroduction even via a new path."""
    offenders = []
    for path in (repo_root / "Live").rglob("*.py"):
        if "__pycache__" in str(path):
            continue
        for lineno, line in enumerate(path.read_text(encoding="utf-8", errors="replace").splitlines(), 1):
            stripped = line.strip()
            if stripped.startswith("#"):
                continue
            if "direct_producer_wiring" in stripped or "install_direct_producer_wiring" in stripped:
                offenders.append(f"{path.relative_to(repo_root)}:{lineno}: {stripped}")

    assert not offenders, "dead producer wiring referenced again:\n  " + "\n  ".join(offenders)


# ---------------------------------------------------------------------------
# A missing table must not look like an empty one
# ---------------------------------------------------------------------------


@pytest.fixture
def conn():
    connection = sqlite3.connect(":memory:")
    connection.execute("CREATE TABLE experiment_runs (id INTEGER PRIMARY KEY)")
    yield connection
    connection.close()


def test_existing_empty_table_counts_zero(conn):
    count, error = _count_table(conn, "experiment_runs")

    assert count == 0
    assert error is None


def test_existing_populated_table_counts_rows(conn):
    conn.execute("INSERT INTO experiment_runs (id) VALUES (1)")
    conn.execute("INSERT INTO experiment_runs (id) VALUES (2)")

    count, error = _count_table(conn, "experiment_runs")

    assert count == 2
    assert error is None


def test_missing_table_is_distinguishable_from_empty(conn):
    """The defect: a table that does not exist reported as ``0``.

    On a fresh install nothing runs ``migrate_quant_schema`` from a visible
    place — ``load_quant_dashboard`` never calls it — so every count query
    hits a missing table and the dashboard renders ten reassuring zeroes. The
    user cannot tell "no research has run yet" from "the schema was never
    created".
    """
    count, error = _count_table(conn, "risk_snapshots")

    assert count == MISSING_TABLE, (
        f"a missing table reported {count}, which is indistinguishable from an "
        f"existing-but-empty table"
    )
    assert count != 0
    assert error is not None and "risk_snapshots" in error


def test_missing_table_sentinel_matches_the_migrations_convention():
    """One convention, not two. AGENTS.md rule 6.

    ``migrations.quant_table_counts`` already used ``-1`` for an unreadable
    table. A second sentinel here would mean two vocabularies for one concept.
    """
    from services.quant_schema.migrations import quant_table_counts  # noqa: F401

    assert MISSING_TABLE == -1


def test_load_quant_dashboard_marks_missing_tables(tmp_path, monkeypatch):
    """End to end: the payload must flag the schema as absent, not empty."""
    from services.quant_dashboard import queries

    db_path = tmp_path / "data" / "catalog" / "data_catalog.sqlite"
    db_path.parent.mkdir(parents=True)
    sqlite3.connect(db_path).close()  # a real but entirely empty database

    payload = queries.load_quant_dashboard(repo_root=tmp_path, backend="sqlite")

    missing = [t for t, c in payload.counts.items() if c == MISSING_TABLE]
    assert missing, (
        f"no table was reported missing against an empty database; counts="
        f"{payload.counts}"
    )
    assert payload.status != "PASS", "an unmigrated schema must not read as PASS"

# ---------------------------------------------------------------------------
# Dropped tables (owner decision, bd ReEquity-e9s.1)
# ---------------------------------------------------------------------------

DROPPED = ("feature_snapshots", "risk_snapshots", "model_candidates")
SURVIVING = (
    "symbols",
    "experiment_runs",
    "strategy_runs",
    "backtest_runs",
    "walk_forward_runs",
    "universe_runs",
    "data_quality_events",
)


def test_quant_tables_has_one_definition():
    """QUANT_TABLES was declared twice, in migrations.py and queries.py.

    Two lists for one concept is AGENTS.md rule 6, and they would drift the
    moment a table was added or dropped — which is exactly what this change
    does.
    """
    from services.quant_dashboard import queries
    from services.quant_schema import migrations

    assert queries.QUANT_TABLES is migrations.QUANT_TABLES, (
        "queries.QUANT_TABLES must BE migrations.QUANT_TABLES, not a copy that "
        "happens to have equal contents"
    )


@pytest.mark.parametrize("table", DROPPED)
def test_dropped_tables_are_not_advertised(table):
    """The owner chose to drop these rather than invent producers.

    They had zero writers, so the dashboard was reporting on capability that
    did not exist. Rule 4: shipping neither a producer nor a deletion is not
    progress.
    """
    from services.quant_schema.migrations import QUANT_TABLES

    assert table not in QUANT_TABLES


@pytest.mark.parametrize("table", SURVIVING)
def test_surviving_tables_are_still_advertised(table):
    from services.quant_schema.migrations import QUANT_TABLES

    assert table in QUANT_TABLES


def test_quant_tables_is_exactly_the_surviving_set():
    from services.quant_schema.migrations import QUANT_TABLES

    assert sorted(QUANT_TABLES) == sorted(SURVIVING)


@pytest.mark.parametrize("table", DROPPED)
def test_dropped_tables_have_no_ddl(table):
    """No CREATE TABLE, so a fresh install does not get them."""
    import sqlite3

    from services.quant_schema.migrations import _statements

    # _statements(db) inspects the connection; a plain sqlite3 connection has
    # no .backend attribute, so _backend() falls back to "sqlite".
    ddl = " ".join(_statements(sqlite3.connect(":memory:")))
    assert f"CREATE TABLE IF NOT EXISTS {table}" not in ddl
    assert f"CREATE TABLE {table}" not in ddl


@pytest.mark.parametrize(
    "helper",
    ("insert_feature_snapshot", "insert_risk_snapshot", "insert_model_candidate"),
)
def test_dropped_tables_insert_helpers_are_gone(helper):
    """Keeping a helper for a table that no longer exists is rule 4 again."""
    import services.quant_schema as quant_schema
    from services.quant_schema import repository

    assert not hasattr(repository, helper), f"repository.{helper} still exists"
    assert not hasattr(quant_schema, helper), f"{helper} still re-exported"


def test_migration_creates_exactly_the_surviving_tables(tmp_path):
    """End to end against a real throwaway SQLite file."""
    import sqlite3

    from services.quant_schema.migrations import migrate_quant_schema

    db_path = tmp_path / "fresh.sqlite"
    conn = sqlite3.connect(db_path)
    try:
        migrate_quant_schema(conn)
        conn.commit()
        found = {
            row[0]
            for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")
        }
    finally:
        conn.close()

    for table in SURVIVING:
        assert table in found, f"{table} was not created by the migration"
    for table in DROPPED:
        assert table not in found, f"{table} should no longer be created"


def test_symbols_still_has_its_insert_helper():
    """symbols is being WIRED, not dropped — the helper must survive."""
    from services.quant_schema import repository

    assert hasattr(repository, "upsert_symbol")
