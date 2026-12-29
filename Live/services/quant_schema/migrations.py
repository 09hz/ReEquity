from __future__ import annotations

import json
import logging
from collections.abc import Iterator
from contextlib import contextmanager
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


# ---------------------------------------------------------------------------
# Declared foreign keys (bd ReEquity-e9s.2)
#
# child table -> ((child column, parent table, parent column), ...)
#
# Order matters: a table is rebuilt before any table that references it
# (strategy_runs before backtest_runs).
#
# ON DELETE RESTRICT, deliberately. Nothing in the app deletes an experiment
# or a strategy run -- there is no DELETE against these tables anywhere -- so
# the only delete is a hand-run one. CASCADE would let that silently take
# every backtest, walk-forward and universe row of the run with it, and SET
# NULL would leave research results that no longer say what produced them.
# RESTRICT makes such a delete fail loudly instead.
#
# artifact_id is NOT declared, on any table, and that is a decision:
#
# * There is no single parent. Theme runs record the catalog's path-derived id
#   of their theme_report.json (theme_persistence.report_artifact_id) BEFORE
#   any scan has created that data_artifacts row, so an FK would reject every
#   live Theme run. result_capture records the artifact writer's id, which
#   lives in db_ingested_artifacts -- the second registry; on the owner's
#   catalog 8 of its 15 ids are absent from data_artifacts.
# * The owner's real catalog holds 32 rows (experiment_runs 1, strategy_runs 5,
#   backtest_runs 15, walk_forward_runs 5, universe_runs 1,
#   data_quality_events 5) whose artifact_id is the retired Research Loop's
#   ABSOLUTE FILE PATH of its report (bd ReEquity-3d0.6). That path maps to
#   one data_artifacts row and two db_ingested_artifacts rows, so no id can
#   be substituted without guessing, and real rows are not rewritten to
#   satisfy a constraint.
# * data_artifacts ids are re-keyed by a catalog rescan
#   (data_catalog.migrations.migrate_artifact_ids_to_paths).
# ---------------------------------------------------------------------------

QUANT_FOREIGN_KEYS: dict[str, tuple[tuple[str, str, str], ...]] = {
    "strategy_runs": (("experiment_id", "experiment_runs", "experiment_id"),),
    "backtest_runs": (
        ("strategy_run_id", "strategy_runs", "strategy_run_id"),
        ("experiment_id", "experiment_runs", "experiment_id"),
    ),
    "walk_forward_runs": (("experiment_id", "experiment_runs", "experiment_id"),),
    "universe_runs": (("experiment_id", "experiment_runs", "experiment_id"),),
}

FOREIGN_KEY_ON_DELETE = "RESTRICT"


def _table_ddl(table: str, name: str | None = None) -> str:
    """The typed DDL for ``table``. Single definition (rule 6).

    Built from ``_required_columns()``: the first column is the primary key,
    and ``QUANT_FOREIGN_KEYS`` supplies the REFERENCES clauses, so a fresh
    catalog gets exactly the constraints the rebuild declares. ``name`` lets
    a rebuild stage the same shape under a temporary name.
    """
    columns = _required_columns()[table]
    primary_key = next(iter(columns))
    references = {
        column: (parent, parent_column)
        for column, parent, parent_column in QUANT_FOREIGN_KEYS.get(table, ())
    }
    lines = []
    for column, column_type in columns.items():
        line = f"{column} {column_type}"
        if column == primary_key:
            line += " PRIMARY KEY"
        if column in references:
            parent, parent_column = references[column]
            line += f" REFERENCES {parent}({parent_column}) ON DELETE {FOREIGN_KEY_ON_DELETE}"
        lines.append(line)
    body = ",\n            ".join(lines)
    return f"\n        CREATE TABLE IF NOT EXISTS {name or table} (\n            {body}\n        )\n        "


def _experiment_runs_ddl(table: str = "experiment_runs") -> str:
    """The typed ``experiment_runs`` DDL under ``table`` (for the rebuild)."""
    return _table_ddl("experiment_runs", table)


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


# ---------------------------------------------------------------------------
# The one-time foreign-key rebuild (bd ReEquity-e9s.2)
#
# SQLite cannot ADD a constraint to an existing table, so a catalog created
# before the constraints existed gets each child table rebuilt once: stage the
# typed DDL (which now carries REFERENCES) under *_fk_rebuild, copy every row
# verbatim, drop, rename, restore the table's indexes and triggers. Same shape
# as the experiment_runs rebuild above.
#
# It never loses a row to get a constraint. A table is REFUSED -- logged,
# reported, and left exactly as it was -- when any row would violate the new
# constraint (an orphan), or when it carries a column the typed schema does
# not have. Refusal is per table; the others still get their constraints.
# ---------------------------------------------------------------------------

logger = logging.getLogger(__name__)

FK_DECLARED = "declared"
FK_ALREADY_DECLARED = "already declared"
FK_REFUSED = "refused"
FK_DEFERRED = "deferred"


def _connection(db: Any) -> Any:
    return db.conn if hasattr(db, "conn") else db


def _scalar(db: Any, sql: str) -> Any:
    cur = _cursor(db)
    try:
        cur.execute(sql)
        row = cur.fetchone()
        return None if row is None else tuple(row)[0]
    finally:
        cur.close()


def _declared_foreign_keys(db: Any, table: str) -> set[tuple[str, str, str, str]]:
    """``{(column, parent, parent_column, on_delete)}`` as SQLite reports it."""
    rows = _fetch_dicts(db, f'PRAGMA foreign_key_list("{table}")')
    return {
        (str(row["from"]), str(row["table"]), str(row["to"]), str(row["on_delete"]).upper())
        for row in rows
    }


def _expected_foreign_keys(table: str) -> set[tuple[str, str, str, str]]:
    return {
        (column, parent, parent_column, FOREIGN_KEY_ON_DELETE)
        for column, parent, parent_column in QUANT_FOREIGN_KEYS[table]
    }


def orphan_counts(db: Any, table: str) -> dict[str, int]:
    """Rows of ``table`` that a declared foreign key would reject, per link.

    A NULL reference is not an orphan: the columns stay nullable, and SQLite
    does not check a NULL foreign key.
    """
    counts: dict[str, int] = {}
    for column, parent, parent_column in QUANT_FOREIGN_KEYS[table]:
        count = _scalar(
            db,
            f'SELECT COUNT(*) FROM "{table}" AS child WHERE child."{column}" IS NOT NULL '
            f'AND NOT EXISTS (SELECT 1 FROM "{parent}" AS parent '
            f'WHERE parent."{parent_column}" = child."{column}")',
        )
        counts[f"{table}.{column} -> {parent}.{parent_column}"] = int(count or 0)
    return counts


@contextmanager
def _foreign_keys_suspended(db: Any) -> Iterator[bool]:
    """Turn enforcement off for a schema rebuild; yield whether it could be.

    Dropping a table that other tables reference is an implicit DELETE, which
    an enforced constraint rejects even when the rows come straight back under
    the same name -- this is SQLite's documented table-rebuild procedure, and
    deferring the constraints does not help. ``PRAGMA foreign_keys`` is a
    silent no-op inside a transaction, so on a connection that already has one
    open this yields False and the caller must not rebuild referenced tables.
    The previous setting is always restored; each rebuild re-checks its own
    table with ``PRAGMA foreign_key_check`` before committing.
    """
    conn = _connection(db)
    if getattr(conn, "in_transaction", False):
        yield False
        return
    previous = int(_scalar(db, "PRAGMA foreign_keys") or 0)
    _execute(db, "PRAGMA foreign_keys = OFF")
    try:
        yield True
    finally:
        _execute(db, f"PRAGMA foreign_keys = {'ON' if previous else 'OFF'}")


def _rebuild_with_foreign_keys(db: Any, table: str) -> str:
    """Rebuild one child table so it carries its declared constraints."""
    typed = list(_required_columns()[table])
    existing = _column_names(db, table)
    if not existing:
        return f"{FK_REFUSED}: table does not exist"
    extra = sorted(existing - set(typed))
    if extra:
        return (
            f"{FK_REFUSED}: columns not in the typed schema would be lost: "
            f"{', '.join(extra)}"
        )
    orphans = {link: n for link, n in orphan_counts(db, table).items() if n}
    if orphans:
        detail = "; ".join(f"{n} row(s) {link} reference nothing" for link, n in orphans.items())
        return f"{FK_REFUSED}: {detail}"

    from .repository import copy_table_rows

    staged = f"{table}_fk_rebuild"
    columns = [column for column in typed if column in existing]
    rows_before = int(_scalar(db, f'SELECT COUNT(*) FROM "{table}"') or 0)
    dependants = [
        str(row["sql"])
        for row in _fetch_dicts(
            db,
            "SELECT sql FROM sqlite_master WHERE tbl_name = '"
            + table
            + "' AND type IN ('index', 'trigger') AND sql IS NOT NULL",
        )
    ]
    savepoint = f"quant_fk_rebuild_{table}"
    _execute(db, f"SAVEPOINT {savepoint}")
    try:
        _execute(db, f'DROP TABLE IF EXISTS "{staged}"')
        _execute(db, _table_ddl(table, staged))
        copied = copy_table_rows(db, source=table, target=staged, columns=columns)
        if copied != rows_before:
            raise RuntimeError(f"copied {copied} of {rows_before} rows")
        _execute(db, f'DROP TABLE "{table}"')
        _execute(db, f'ALTER TABLE "{staged}" RENAME TO "{table}"')
        for sql in dependants:
            _execute(db, sql)
        violations = _fetch_dicts(db, f'PRAGMA foreign_key_check("{table}")')
        if violations:
            raise RuntimeError(f"{len(violations)} foreign key violation(s) after the copy")
        if _declared_foreign_keys(db, table) != _expected_foreign_keys(table):
            raise RuntimeError("rebuilt table does not carry the declared constraints")
    except Exception as exc:
        _execute(db, f"ROLLBACK TO {savepoint}")
        _execute(db, f"RELEASE {savepoint}")
        return f"{FK_REFUSED}: rebuild failed and was rolled back: {type(exc).__name__}: {exc}"
    _execute(db, f"RELEASE {savepoint}")
    return f"{FK_DECLARED}: {rows_before} row(s) kept"


def declare_foreign_keys(db: Any, *, suspended: bool | None = None) -> dict[str, str]:
    """Give every child table its declared constraints. Once; safe to re-run.

    Returns ``{table: outcome}`` where outcome starts with ``declared``,
    ``already declared``, ``refused`` (table untouched, reason given) or
    ``deferred`` (the connection had an open transaction). Every outcome that
    is not a success is logged at WARNING. ``suspended`` is for
    ``migrate_quant_schema``, which already holds enforcement off.
    """
    report: dict[str, str] = {}
    pending = []
    for table in QUANT_FOREIGN_KEYS:
        if _declared_foreign_keys(db, table) == _expected_foreign_keys(table):
            report[table] = FK_ALREADY_DECLARED
        else:
            pending.append(table)

    if pending:
        if suspended is None:
            with _foreign_keys_suspended(db) as off:
                report.update(_rebuild_pending(db, pending, off))
        else:
            report.update(_rebuild_pending(db, pending, suspended))

    for table, outcome in report.items():
        if outcome.startswith((FK_REFUSED, FK_DEFERRED)):
            logger.warning("quant schema foreign keys: %s %s", table, outcome)
        elif outcome.startswith(FK_DECLARED):
            logger.info("quant schema foreign keys: %s %s", table, outcome)
    return {table: report[table] for table in QUANT_FOREIGN_KEYS}


def _rebuild_pending(db: Any, pending: list[str], suspended: bool) -> dict[str, str]:
    if not suspended:
        return {
            table: f"{FK_DEFERRED}: the connection has an open transaction, "
            "so enforcement could not be suspended for the rebuild"
            for table in pending
        }
    return {table: _rebuild_with_foreign_keys(db, table) for table in pending}


def _statements(db: Any = None) -> list[str]:
    # The DDL is SQLite-only and no longer depends on the connection; ``db`` is
    # optional and ignored (tests pass a connection to inspect the DDL).
    # One generated CREATE TABLE per typed table, parents before children.
    return [
        *(_table_ddl(table) for table in QUANT_TABLES),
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


def migrate_quant_schema(db: Any) -> dict[str, str]:
    """Bring the typed schema up to date; return the foreign-key report.

    The report is ``declare_foreign_keys``'s ``{table: outcome}``. Callers that
    only need the migration to happen may ignore it; refusals are logged.
    """
    statements = _statements()
    table_statements = [statement for statement in statements if "CREATE TABLE" in statement.upper()]
    index_statements = [
        statement
        for statement in statements
        if statement.lstrip().upper().startswith(("CREATE INDEX", "CREATE UNIQUE INDEX"))
    ]

    for statement in table_statements:
        _execute(db, statement)
    # Both rebuilds drop and recreate tables that others may reference, so
    # they run with enforcement suspended (see _foreign_keys_suspended).
    with _foreign_keys_suspended(db) as suspended:
        # Before the generic column top-up: the rebuild replaces the whole
        # table, so ALTERing typed columns onto the merged one first would be
        # wasted work.
        _rebuild_legacy_experiment_runs(db)
        _upgrade_legacy_tables(db)
        # After the top-up, so every typed column exists to be copied.
        report = declare_foreign_keys(db, suspended=suspended)
    for statement in index_statements:
        _execute(db, statement)
    _commit(db)
    return report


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
