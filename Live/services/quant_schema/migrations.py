from __future__ import annotations

import json
from typing import Any


#: The typed tables this schema owns. SINGLE definition — services/experiments
#: imports this list rather than keeping its own copy (AGENTS.md rule 6).
#:
#: feature_snapshots, risk_snapshots and model_candidates were DROPPED on
#: 2026-11-28 (bd ReEquity-e9s.1, owner decision). They had an insert helper
#: that NOTHING called — zero writers of any kind — so the dashboard counted
#: and tiled three tables that could never contain data, reporting on
#: capability that did not exist. Rule 4: shipping neither a producer nor a
#: deletion is not progress.
QUANT_TABLES = [
    "symbols",
    "experiment_runs",
    "strategy_runs",
    "backtest_runs",
    "walk_forward_runs",
    "universe_runs",
    "data_quality_events",
]


def _cursor(db: Any):
    return db.cursor() if hasattr(db, "cursor") else db.conn.cursor()


def _commit(db: Any) -> None:
    if hasattr(db, "commit"):
        db.commit()
    elif hasattr(db, "conn"):
        db.conn.commit()


def _execute(db: Any, sql: str, params: tuple | list | None = None) -> None:
    cur = _cursor(db)
    try:
        if params is None:
            cur.execute(sql)
        else:
            cur.execute(sql, tuple(params))
    finally:
        cur.close()


def _fetch_dicts(db: Any, sql: str) -> list[dict[str, Any]]:
    cur = _cursor(db)
    try:
        cur.execute(sql)
        names = [str(column[0]) for column in cur.description or []]
        return [dict(zip(names, tuple(row), strict=False)) for row in cur.fetchall()]
    finally:
        cur.close()


#: SQLite column types for the logical kinds used below. JSON and timestamps
#: are stored as TEXT; booleans as INTEGER 0/1.
json_t = "TEXT"
ts_t = "TEXT"
bool_t = "INTEGER"
int_t = "INTEGER"
real_t = "REAL"


def _required_columns() -> dict[str, dict[str, str]]:
    """Return additive column definitions for canonical Quant Schema tables."""

    return {
        "symbols": {
            "symbol": "TEXT",
            "name": "TEXT",
            "asset_type": "TEXT",
            "exchange": "TEXT",
            "currency": "TEXT",
            "sector": "TEXT",
            "industry": "TEXT",
            "active": bool_t,
            "metadata_json": json_t,
            "created_at": ts_t,
            "updated_at": ts_t,
        },
        "experiment_runs": {
            "experiment_id": "TEXT",
            "module": "TEXT",
            "experiment_name": "TEXT",
            "status": "TEXT",
            "started_at": ts_t,
            "finished_at": ts_t,
            "config_json": json_t,
            "notes": "TEXT",
            "artifact_id": "TEXT",
            "created_at": ts_t,
        },
        "strategy_runs": {
            "strategy_run_id": "TEXT",
            "experiment_id": "TEXT",
            "artifact_id": "TEXT",
            "strategy_name": "TEXT",
            "strategy_family": "TEXT",
            "symbol": "TEXT",
            "timeframe": "TEXT",
            "parameters_json": json_t,
            "signal_count": int_t,
            "status": "TEXT",
            "created_at": ts_t,
        },
        "backtest_runs": {
            "backtest_run_id": "TEXT",
            "strategy_run_id": "TEXT",
            "experiment_id": "TEXT",
            "artifact_id": "TEXT",
            "symbol": "TEXT",
            "strategy_name": "TEXT",
            "timeframe": "TEXT",
            "start_date": "TEXT",
            "end_date": "TEXT",
            "initial_capital": real_t,
            "ending_capital": real_t,
            "total_return": real_t,
            "cagr": real_t,
            "sharpe": real_t,
            "sortino": real_t,
            "max_drawdown": real_t,
            "win_rate": real_t,
            "profit_factor": real_t,
            "trade_count": int_t,
            "turnover": real_t,
            "fees": real_t,
            "slippage": real_t,
            "status": "TEXT",
            "metrics_json": json_t,
            "created_at": ts_t,
        },
        "walk_forward_runs": {
            "walk_forward_run_id": "TEXT",
            "experiment_id": "TEXT",
            "artifact_id": "TEXT",
            "symbol": "TEXT",
            "strategy_name": "TEXT",
            "timeframe": "TEXT",
            "train_start": "TEXT",
            "train_end": "TEXT",
            "test_start": "TEXT",
            "test_end": "TEXT",
            "window_count": int_t,
            "avg_sharpe": real_t,
            "median_sharpe": real_t,
            "avg_return": real_t,
            "max_drawdown": real_t,
            "pass_rate": real_t,
            "stability_score": real_t,
            "status": "TEXT",
            "metrics_json": json_t,
            "created_at": ts_t,
        },
        "universe_runs": {
            "universe_run_id": "TEXT",
            "experiment_id": "TEXT",
            "artifact_id": "TEXT",
            "universe_name": "TEXT",
            "theme": "TEXT",
            "symbol_count": int_t,
            "selected_count": int_t,
            "symbols_json": json_t,
            "ranking_json": json_t,
            "status": "TEXT",
            "created_at": ts_t,
        },
        "data_quality_events": {
            "event_id": "TEXT",
            "artifact_id": "TEXT",
            "symbol": "TEXT",
            "dataset_name": "TEXT",
            "severity": "TEXT",
            "event_type": "TEXT",
            "message": "TEXT",
            "details_json": json_t,
            "created_at": ts_t,
        },
    }


def _column_names(db: Any, table: str) -> set[str]:
    cur = _cursor(db)
    try:
        cur.execute(f'PRAGMA table_info("{table}")')
        rows = cur.fetchall()
        names: set[str] = set()
        for row in rows:
            if hasattr(row, "keys") and "name" in row.keys():
                names.add(str(row["name"]))
            else:
                names.add(str(row[1]))
        return names
    finally:
        cur.close()


def _upgrade_legacy_tables(db: Any) -> None:
    """Add any column a canonical table is missing. Generic, and still needed.

    This is NOT the experiment_runs shim -- that was
    ``_backfill_legacy_experiment_runs``, deleted in bd ReEquity-e9s.4 and
    replaced by the one-time rebuild below. This function is additive and
    table-agnostic, and it is what carries older catalogs onto later columns
    (``artifact_id`` on ``strategy_runs`` / ``backtest_runs`` /
    ``walk_forward_runs`` / ``universe_runs``, bd ReEquity-5ut.11). Keep it.
    """
    for table, columns in _required_columns().items():
        existing = _column_names(db, table)
        for column, column_type in columns.items():
            if column in existing:
                continue
            _execute(db, f'ALTER TABLE "{table}" ADD COLUMN "{column}" {column_type}')
            existing.add(column)


# ---------------------------------------------------------------------------
# The one-time experiment_runs rebuild (bd ReEquity-e9s.4)
#
# ``services/data_catalog/storage.py`` used to create a DIFFERENT table under
# the same name in the same SQLite file (``run_id`` PK, ``run_type``, ``symbol``,
# ``strategy_family``, ``completed_at``, ``metrics_json``, ``metadata_json``).
# It no longer does (bd ReEquity-5ut.9), but catalogs written before that hold
# the MERGED physical table: the data_catalog columns with the typed columns
# ALTERed in on top. quant_schema used to cope by re-running a lossy
# column-to-column UPDATE backfill on every single migrate -- a second logical
# model living inside the first, which AGENTS.md rule 6 forbids.
#
# The backfill is replaced by the rebuild below: it runs once, converts the
# merged table into exactly the typed one, and is a no-op on an already-typed
# table. There is now one logical model.
# ---------------------------------------------------------------------------

#: Columns only the retired data_catalog table had. Any one of them present in
#: ``experiment_runs`` means the merged shape, hence a rebuild.
LEGACY_EXPERIMENT_RUNS_COLUMNS = (
    "run_id",
    "run_type",
    "completed_at",
    "metrics_json",
    "metadata_json",
    "symbol",
    "strategy_family",
)

#: legacy column -> typed column, applied only where the typed value is empty.
#: This is the mapping the deleted backfill used; it is now applied once.
_LEGACY_EXPERIMENT_RUNS_ALIASES = {
    "experiment_id": "run_id",
    "module": "run_type",
    "finished_at": "completed_at",
    "config_json": "metadata_json",
    "created_at": "started_at",
}

#: Where legacy values with no typed home are parked inside ``config_json``.
LEGACY_COLUMNS_KEY = "_legacy_columns"
#: Set in ``config_json`` when the row's ``experiment_id`` had to be invented.
LEGACY_ID_SOURCE_KEY = "_legacy_experiment_id"
#: Set in ``config_json`` when the legacy ``config_json`` was not a JSON object.
LEGACY_CONFIG_KEY = "_legacy_config_json"

_REBUILD_TABLE = "experiment_runs_rebuild"
_EXPERIMENT_RUNS_INDEX = (
    "CREATE UNIQUE INDEX IF NOT EXISTS idx_experiment_runs_experiment_id "
    "ON experiment_runs(experiment_id)"
)


def _experiment_runs_ddl(table: str = "experiment_runs") -> str:
    """The typed ``experiment_runs`` DDL. Single definition (rule 6).

    ``table`` lets the rebuild build the same shape under a temporary name.
    """
    return f"""
        CREATE TABLE IF NOT EXISTS "{table}" (
            experiment_id TEXT PRIMARY KEY,
            module TEXT,
            experiment_name TEXT,
            status TEXT,
            started_at {ts_t},
            finished_at {ts_t},
            config_json {json_t},
            notes TEXT,
            artifact_id TEXT,
            created_at {ts_t}
        )
        """


def _empty(value: Any) -> bool:
    return value is None or value == ""


def _carries_nothing(value: Any) -> bool:
    """True for a value with no information: NULL, "", or an empty JSON literal.

    The real catalog's merged rows all carry ``metrics_json``/``metadata_json``
    of ``"{}"``; parking those under ``_legacy_columns`` would be noise, not
    preservation. Anything with content is kept.
    """
    if _empty(value):
        return True
    if isinstance(value, bytes):
        value = value.decode("utf-8", "replace")
    return isinstance(value, str) and value.strip() in ("{}", "[]", "null")


def _derive_experiment_id(row: dict[str, Any], used: set[str]) -> tuple[str, str]:
    """``(experiment_id, provenance)`` for one legacy row.

    A row with neither ``experiment_id`` nor ``run_id`` is kept under a
    synthesized ``legacy-row-<rowid>`` id rather than dropped -- it is still a
    record that something ran, and the Experiments screen can open it. A row
    whose id collides with one already taken (possible because the merged table
    was keyed on ``run_id``, not ``experiment_id``) keeps its value with a
    ``-dup-<rowid>`` suffix. Both cases are recorded in ``config_json`` under
    ``_legacy_experiment_id`` so the rename is never silent.
    """
    rowid = row.get("_rowid")
    candidate = str(row.get("experiment_id") or "").strip()
    provenance = ""
    if not candidate:
        candidate = f"legacy-row-{rowid}"
        provenance = "synthesized-from-rowid"
    if candidate in used:
        candidate = f"{candidate}-dup-{rowid}"
        provenance = "deduplicated"
    suffix = 2
    while candidate in used:
        candidate = f"{candidate}-{suffix}"
        suffix += 1
    return candidate, provenance


def _map_legacy_experiment_row(
    row: dict[str, Any], typed_names: list[str], used: set[str]
) -> list[Any]:
    """One merged row as typed values, carrying every legacy value with it."""
    out = {name: row.get(name) for name in typed_names}

    consumed: set[str] = set()
    for target, source in _LEGACY_EXPERIMENT_RUNS_ALIASES.items():
        if _empty(out.get(target)) and not _carries_nothing(row.get(source)):
            out[target] = row[source]
            consumed.add(source)
        elif source in row and out.get(target) == row.get(source):
            # Already identical: the legacy value is represented, not lost.
            consumed.add(source)

    experiment_id, provenance = _derive_experiment_id(
        {**out, "_rowid": row.get("_rowid")}, used
    )
    out["experiment_id"] = experiment_id
    used.add(experiment_id)

    leftovers = {
        name: value
        for name, value in row.items()
        if name != "_rowid"
        and name not in typed_names
        and name not in consumed
        and not _carries_nothing(value)
    }
    if leftovers or provenance:
        out["config_json"] = _merge_config_json(out.get("config_json"), leftovers, provenance)
    return [out[name] for name in typed_names]


def _merge_config_json(raw: Any, leftovers: dict[str, Any], provenance: str) -> str:
    """``config_json`` with the legacy leftovers folded in as JSON."""
    payload: dict[str, Any] = {}
    if isinstance(raw, bytes):
        raw = raw.decode("utf-8", "replace")
    if isinstance(raw, str) and raw.strip():
        try:
            parsed = json.loads(raw)
        except ValueError:
            parsed = None
        if isinstance(parsed, dict):
            payload = dict(parsed)
        else:
            payload[LEGACY_CONFIG_KEY] = raw
    elif not _empty(raw):
        payload[LEGACY_CONFIG_KEY] = str(raw)
    if leftovers:
        payload[LEGACY_COLUMNS_KEY] = {k: leftovers[k] for k in sorted(leftovers)}
    if provenance:
        payload[LEGACY_ID_SOURCE_KEY] = provenance
    return json.dumps(payload, sort_keys=True, default=str)


def _rebuild_legacy_experiment_runs(db: Any) -> bool:
    """Rebuild a merged ``experiment_runs`` into the typed shape. Once.

    Returns True when a rebuild happened. On an already-typed table (or no
    table at all) this is a no-op and returns False, so calling it on every
    migrate costs one ``PRAGMA table_info``.
    """
    existing = _column_names(db, "experiment_runs")
    if not existing or not existing.intersection(LEGACY_EXPERIMENT_RUNS_COLUMNS):
        return False

    typed_names = list(_required_columns()["experiment_runs"])
    try:
        rows = _fetch_dicts(db, 'SELECT rowid AS _rowid, * FROM "experiment_runs"')
    except Exception:
        # WITHOUT ROWID tables have no rowid; positional index stands in for it.
        rows = [
            {**row, "_rowid": index}
            for index, row in enumerate(_fetch_dicts(db, 'SELECT * FROM "experiment_runs"'), 1)
        ]

    used: set[str] = set()
    mapped = [_map_legacy_experiment_row(row, typed_names, used) for row in rows]

    # repository.py is the single owner of writes to the typed schema
    # (bd ReEquity-e9s.5), so the copy goes through its verbatim writer rather
    # than raw SQL here. Imported late: repository has no need of migrations.
    from .repository import insert_experiment_run_rows

    # One transaction: a half-rebuilt catalog would be worse than a merged one.
    # SAVEPOINT rather than BEGIN because the caller's connection may already
    # have an implicit transaction open.
    _execute(db, "SAVEPOINT quant_experiment_runs_rebuild")
    try:
        _execute(db, f'DROP TABLE IF EXISTS "{_REBUILD_TABLE}"')
        _execute(db, _experiment_runs_ddl(_REBUILD_TABLE))
        insert_experiment_run_rows(
            db, mapped, columns=typed_names, table=_REBUILD_TABLE, commit=False
        )
        _execute(db, 'DROP TABLE "experiment_runs"')
        _execute(db, f'ALTER TABLE "{_REBUILD_TABLE}" RENAME TO "experiment_runs"')
        _execute(db, _EXPERIMENT_RUNS_INDEX)
    except Exception:
        _execute(db, "ROLLBACK TO quant_experiment_runs_rebuild")
        _execute(db, "RELEASE quant_experiment_runs_rebuild")
        raise
    _execute(db, "RELEASE quant_experiment_runs_rebuild")
    return True


def _statements(db: Any = None) -> list[str]:
    # The DDL is SQLite-only and no longer depends on the connection; ``db`` is
    # optional and ignored (tests pass a connection to inspect the DDL).
    return [
        f"""
        CREATE TABLE IF NOT EXISTS symbols (
            symbol TEXT PRIMARY KEY,
            name TEXT,
            asset_type TEXT,
            exchange TEXT,
            currency TEXT,
            sector TEXT,
            industry TEXT,
            active {bool_t},
            metadata_json {json_t},
            created_at {ts_t},
            updated_at {ts_t}
        )
        """,
        _experiment_runs_ddl(),
        f"""
        CREATE TABLE IF NOT EXISTS strategy_runs (
            strategy_run_id TEXT PRIMARY KEY,
            experiment_id TEXT,
            artifact_id TEXT,
            strategy_name TEXT,
            strategy_family TEXT,
            symbol TEXT,
            timeframe TEXT,
            parameters_json {json_t},
            signal_count {int_t},
            status TEXT,
            created_at {ts_t}
        )
        """,
        f"""
        CREATE TABLE IF NOT EXISTS backtest_runs (
            backtest_run_id TEXT PRIMARY KEY,
            strategy_run_id TEXT,
            experiment_id TEXT,
            artifact_id TEXT,
            symbol TEXT,
            strategy_name TEXT,
            timeframe TEXT,
            start_date TEXT,
            end_date TEXT,
            initial_capital {real_t},
            ending_capital {real_t},
            total_return {real_t},
            cagr {real_t},
            sharpe {real_t},
            sortino {real_t},
            max_drawdown {real_t},
            win_rate {real_t},
            profit_factor {real_t},
            trade_count {int_t},
            turnover {real_t},
            fees {real_t},
            slippage {real_t},
            status TEXT,
            metrics_json {json_t},
            created_at {ts_t}
        )
        """,
        f"""
        CREATE TABLE IF NOT EXISTS walk_forward_runs (
            walk_forward_run_id TEXT PRIMARY KEY,
            experiment_id TEXT,
            artifact_id TEXT,
            symbol TEXT,
            strategy_name TEXT,
            timeframe TEXT,
            train_start TEXT,
            train_end TEXT,
            test_start TEXT,
            test_end TEXT,
            window_count {int_t},
            avg_sharpe {real_t},
            median_sharpe {real_t},
            avg_return {real_t},
            max_drawdown {real_t},
            pass_rate {real_t},
            stability_score {real_t},
            status TEXT,
            metrics_json {json_t},
            created_at {ts_t}
        )
        """,
        f"""
        CREATE TABLE IF NOT EXISTS universe_runs (
            universe_run_id TEXT PRIMARY KEY,
            experiment_id TEXT,
            artifact_id TEXT,
            universe_name TEXT,
            theme TEXT,
            symbol_count {int_t},
            selected_count {int_t},
            symbols_json {json_t},
            ranking_json {json_t},
            status TEXT,
            created_at {ts_t}
        )
        """,
        f"""
        CREATE TABLE IF NOT EXISTS data_quality_events (
            event_id TEXT PRIMARY KEY,
            artifact_id TEXT,
            symbol TEXT,
            dataset_name TEXT,
            severity TEXT,
            event_type TEXT,
            message TEXT,
            details_json {json_t},
            created_at {ts_t}
        )
        """,
        _EXPERIMENT_RUNS_INDEX,
        "CREATE INDEX IF NOT EXISTS idx_strategy_runs_symbol ON strategy_runs(symbol)",
        "CREATE INDEX IF NOT EXISTS idx_strategy_runs_strategy ON strategy_runs(strategy_name)",
        "CREATE INDEX IF NOT EXISTS idx_strategy_runs_created_at ON strategy_runs(created_at)",
        "CREATE INDEX IF NOT EXISTS idx_backtest_runs_symbol ON backtest_runs(symbol)",
        "CREATE INDEX IF NOT EXISTS idx_backtest_runs_strategy ON backtest_runs(strategy_name)",
        "CREATE INDEX IF NOT EXISTS idx_backtest_runs_sharpe ON backtest_runs(sharpe)",
        "CREATE INDEX IF NOT EXISTS idx_backtest_runs_created_at ON backtest_runs(created_at)",
        "CREATE INDEX IF NOT EXISTS idx_walk_forward_runs_symbol ON walk_forward_runs(symbol)",
        "CREATE INDEX IF NOT EXISTS idx_walk_forward_runs_strategy ON walk_forward_runs(strategy_name)",
        "CREATE INDEX IF NOT EXISTS idx_universe_runs_theme ON universe_runs(theme)",
        "CREATE INDEX IF NOT EXISTS idx_data_quality_events_symbol ON data_quality_events(symbol)",
        "CREATE INDEX IF NOT EXISTS idx_data_quality_events_severity ON data_quality_events(severity)",
    ]


def migrate_quant_schema(db: Any) -> None:
    statements = _statements()
    table_statements = [statement for statement in statements if "CREATE TABLE" in statement.upper()]
    index_statements = [
        statement
        for statement in statements
        if statement.lstrip().upper().startswith(("CREATE INDEX", "CREATE UNIQUE INDEX"))
    ]

    for statement in table_statements:
        _execute(db, statement)
    # Before the generic column top-up: the rebuild replaces the whole table,
    # so ALTERing typed columns onto the merged one first would be wasted work.
    _rebuild_legacy_experiment_runs(db)
    _upgrade_legacy_tables(db)
    for statement in index_statements:
        _execute(db, statement)
    _commit(db)


def quant_table_counts(db: Any) -> dict[str, int]:
    counts: dict[str, int] = {}
    for table in QUANT_TABLES:
        cur = _cursor(db)
        try:
            cur.execute(f"SELECT COUNT(*) AS n FROM {table}")
            row = cur.fetchone()
            if isinstance(row, dict):
                counts[table] = int(row.get("n", 0))
            else:
                counts[table] = int(row[0])
        except Exception:
            counts[table] = -1
        finally:
            cur.close()
    return counts
