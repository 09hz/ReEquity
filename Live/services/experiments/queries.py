"""Read-only queries behind the Experiments tab.

One tab, two databases' worth of tables (bd ReEquity-3d0.6): the typed quant
schema (``experiment_runs`` ... ``universe_runs``) is the index of research
runs, and the Data Catalog's ``data_artifacts`` lists the files those runs
wrote. ``list_runs`` is the master list; ``load_run_detail`` is the detail
pane, joining one run to its artifacts.

Both normally live in ``Live/data/catalog/data_catalog.sqlite``, but they are
reached through two configurations (``load_database_config`` honours
``ALGOTRADER_SQLITE_DB_PATH``; the catalog path is fixed), so the join is done
here in Python rather than in one SQL statement.

Everything opens SQLite read-only (``mode=ro``): a screen must never create or
alter the database it shows (bd ReEquity-bx7, bd ReEquity-ixx). Only the
catalog scan writes.
"""

from __future__ import annotations

import json
import sqlite3
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Iterable

# ONE definition of the quant tables, owned by the module that creates them
# (AGENTS.md rule 6; bd ReEquity-e9s.1).
from services.database.config import SQLITE
from services.quant_schema.migrations import QUANT_TABLES

__all__ = [
    "MISSING_TABLE",
    "RUN_KINDS",
    "ExperimentsPayload",
    "count_run_symbols",
    "find_repo_root",
    "list_runs",
    "load_experiments",
    "load_run_detail",
    "parse_run_key",
    "run_key",
    "symbols_of",
]


@dataclass(frozen=True)
class RunKind:
    """How one typed table maps onto a master-list row."""

    label: str
    table: str
    id_column: str
    #: Columns the "strategy" filter searches, first non-empty one is shown.
    strategy_columns: tuple[str, ...]
    #: Column the "symbol" filter searches; universe runs store a JSON list.
    symbol_column: str
    #: Shown in the master list's Summary cell, when present.
    summary_columns: tuple[str, ...]


#: Master-list kinds, in display order. data_quality_events is not a run: its
#: rows are shown in the detail pane of the run whose artifacts they flag.
RUN_KINDS: dict[str, RunKind] = {
    "experiment": RunKind(
        "Experiment",
        "experiment_runs",
        "experiment_id",
        ("experiment_name", "module"),
        "",
        ("experiment_name",),
    ),
    "strategy": RunKind(
        "Strategy",
        "strategy_runs",
        "strategy_run_id",
        ("strategy_name", "strategy_family"),
        "symbol",
        ("strategy_family", "signal_count"),
    ),
    "backtest": RunKind(
        "Backtest",
        "backtest_runs",
        "backtest_run_id",
        ("strategy_name",),
        "symbol",
        ("sharpe", "total_return", "max_drawdown", "trade_count"),
    ),
    "walk_forward": RunKind(
        "Walk-forward",
        "walk_forward_runs",
        "walk_forward_run_id",
        ("strategy_name",),
        "symbol",
        ("window_count", "avg_sharpe", "pass_rate", "stability_score"),
    ),
    "universe": RunKind(
        "Universe",
        "universe_runs",
        "universe_run_id",
        ("universe_name", "theme"),
        "symbols_json",
        ("theme", "selected_count"),
    ),
}

#: Tables holding an ``experiment_id`` and an ``artifact_id``: every artifact
#: id recorded by rows of one experiment is part of that run.
_ARTIFACT_RECORDING_TABLES = tuple(kind.table for kind in RUN_KINDS.values())

_KEY_SEPARATOR = "|"


def run_key(kind: str, row_id: Any) -> str:
    """The master-list selection value for one row: ``<kind>|<row id>``."""
    return f"{kind}{_KEY_SEPARATOR}{row_id}"


def parse_run_key(key: Any) -> tuple[str, str]:
    """Inverse of ``run_key``; ``("", "")`` for anything it did not produce."""
    kind, sep, row_id = str(key or "").partition(_KEY_SEPARATOR)
    if not sep or kind not in RUN_KINDS or not row_id:
        return "", ""
    return kind, row_id


def find_repo_root(start: str | Path | None = None) -> Path:
    """The directory holding ``Live/app.py``, searched upward from ``start``."""
    p = Path(start or Path.cwd()).resolve()
    for c in [p, *p.parents]:
        if (c / "Live" / "app.py").exists():
            return c
        if c.name.lower() == "live" and (c / "app.py").exists():
            return c.parent
    return p


def _connect(repo_root: Path):
    from services.database.backend import connect_database
    from services.database.config import load_database_config

    return connect_database(load_database_config(repo_root=str(repo_root)), read_only=True)


def _catalog_store(repo_root: Path):
    from services.data_catalog.storage import DataCatalogStore, default_data_catalog_paths

    return DataCatalogStore(
        default_data_catalog_paths(Path(repo_root) / "Live")["db_path"], read_only=True
    )


def _tables(conn: sqlite3.Connection) -> set[str]:
    return {row[0] for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}


def _columns(conn: sqlite3.Connection, table: str) -> set[str]:
    return {str(row[1]) for row in conn.execute(f'PRAGMA table_info("{table}")')}


def evaluation_source_of(row: dict[str, Any]) -> str:
    """``evaluation_source`` from the row or from inside its ``metrics_json``.

    Theme runs (and the retired Research Loop) record whether a number came
    from the real engine or a proxy only inside ``metrics_json``; lifting it
    out is what lets the master list badge proxy rows (bd ReEquity-7ti.4).
    """
    if row.get("evaluation_source"):
        return str(row["evaluation_source"])
    metrics = row.get("metrics_json")
    if isinstance(metrics, (str, bytes)):
        try:
            metrics = json.loads(metrics)
        except ValueError:
            return ""
    if isinstance(metrics, dict) and metrics.get("evaluation_source"):
        return str(metrics["evaluation_source"])
    return ""


def _plain(value: Any) -> Any:
    return value if isinstance(value, (str, int, float, bool)) or value is None else str(value)


def _row_dict(row: sqlite3.Row) -> dict[str, Any]:
    return {str(key): _plain(row[key]) for key in row.keys()}


def _summary(spec: RunKind, row: dict[str, Any]) -> str:
    parts = []
    for column in spec.summary_columns:
        value = row.get(column)
        if value in (None, ""):
            continue
        if isinstance(value, float):
            value = f"{value:.4f}"
        parts.append(f"{column}={value}")
    return ", ".join(parts)


def symbols_of(spec: RunKind, value: Any) -> list[str]:
    """The symbols one run row records in ``spec.symbol_column``.

    ONE reading of a run's symbol cell, shared by the master list and the
    Symbols tile (bd ReEquity-3x0): a plain column holds one symbol, universe
    runs hold a JSON list. A value that is not valid JSON is kept as written.
    """
    if not spec.symbol_column or value is None:
        return []
    items: Any = [value]
    if spec.symbol_column == "symbols_json" and isinstance(value, str):
        try:
            items = json.loads(value) or []
        except (ValueError, TypeError):
            items = [value]
        if not isinstance(items, list):
            items = [items]
    return [text for text in (str(item).strip() for item in items if item is not None) if text]


def _master_row(kind: str, spec: RunKind, row: dict[str, Any]) -> dict[str, Any]:
    row_id = row.get(spec.id_column)
    experiment_id = row_id if kind == "experiment" else row.get("experiment_id")
    symbol = ",".join(symbols_of(spec, row.get(spec.symbol_column) if spec.symbol_column else None))
    strategy = next((row.get(c) for c in spec.strategy_columns if row.get(c)), "")
    module = row.get("module") if kind == "experiment" else row.get("run_module")
    return {
        # A legacy table without its id column still lists its rows, but they
        # cannot be opened: there is nothing to look the row up by.
        "key": run_key(kind, row_id) if row_id else "",
        "kind": kind,
        "kind_label": spec.label,
        "run_id": row_id or "",
        "experiment_id": experiment_id or "",
        "created_at": row.get("created_at") or "",
        "symbol": symbol or "",
        "strategy": strategy or "",
        "status": row.get("status") or "",
        "module": module or "",
        "evaluation_source": evaluation_source_of(row),
        "summary": _summary(spec, row),
        "artifact_id": row.get("artifact_id") or "",
    }


def _select_kind(
    conn: sqlite3.Connection,
    kind: str,
    tables: set[str],
    *,
    symbol: str,
    strategy: str,
    status: str,
    date_from: str,
    date_to: str,
    limit: int,
) -> list[dict[str, Any]]:
    spec = RUN_KINDS[kind]
    if spec.table not in tables:
        return []
    columns = _columns(conn, spec.table)
    clauses: list[str] = []
    values: list[Any] = []

    def needs(column: str) -> bool:
        # A filter on a column this (legacy) table lacks cannot match a row.
        return column in columns

    if symbol:
        if not spec.symbol_column or not needs(spec.symbol_column):
            return []
        clauses.append(f"UPPER(t.{spec.symbol_column}) LIKE ?")
        values.append(f"%{symbol.upper()}%")
    if strategy:
        searched = [c for c in spec.strategy_columns if needs(c)]
        if not searched:
            return []
        clauses.append("(" + " OR ".join(f"t.{c} LIKE ?" for c in searched) + ")")
        values.extend(f"%{strategy}%" for _ in searched)
    if status:
        if not needs("status"):
            return []
        clauses.append("UPPER(t.status) = ?")
        values.append(status.upper())
    if date_from or date_to:
        if not needs("created_at"):
            return []
        if date_from:
            clauses.append("substr(t.created_at, 1, 10) >= ?")
            values.append(date_from[:10])
        if date_to:
            clauses.append("substr(t.created_at, 1, 10) <= ?")
            values.append(date_to[:10])

    join = ""
    select = "t.*"
    if (
        kind != "experiment"
        and "experiment_id" in columns
        and "experiment_runs" in tables
        and {"experiment_id", "module"} <= _columns(conn, "experiment_runs")
    ):
        join = " LEFT JOIN experiment_runs e ON e.experiment_id = t.experiment_id"
        select = "t.*, e.module AS run_module"
    where = f" WHERE {' AND '.join(clauses)}" if clauses else ""
    order = " ORDER BY t.created_at DESC" if "created_at" in columns else ""
    sql = f"SELECT {select} FROM {spec.table} t{join}{where}{order} LIMIT ?"
    rows = conn.execute(sql, [*values, int(limit)]).fetchall()
    return [_master_row(kind, spec, _row_dict(row)) for row in rows]


def list_runs(
    *,
    repo_root: str | Path | None = None,
    kind: str = "",
    symbol: str = "",
    strategy: str = "",
    status: str = "",
    date_from: str = "",
    date_to: str = "",
    limit: int = 100,
) -> dict[str, Any]:
    """The master list: typed-schema runs, newest first, filtered.

    Returns ``{"runs": [...], "status_options": [...], "errors": [...]}``.
    ``kind`` restricts to one of ``RUN_KINDS``; ``symbol`` and ``strategy`` are
    case-insensitive substring filters; ``status`` is an exact
    (case-insensitive) match; ``date_from`` / ``date_to`` are inclusive
    ``YYYY-MM-DD`` bounds on ``created_at``. A missing database or table is an
    empty list with the reason in ``errors``, never an exception.
    """
    root = find_repo_root(repo_root)
    limit = max(1, min(int(limit or 100), 1000))
    kinds = [kind] if kind in RUN_KINDS else list(RUN_KINDS)
    filters = {
        "symbol": str(symbol or "").strip(),
        "strategy": str(strategy or "").strip(),
        "status": str(status or "").strip(),
        "date_from": str(date_from or "").strip(),
        "date_to": str(date_to or "").strip(),
    }
    runs: list[dict[str, Any]] = []
    statuses: set[str] = set()
    errors: list[str] = []
    try:
        connection = _connect(root)
    except Exception as exc:
        return {
            "runs": [],
            "status_options": [],
            "errors": [f"connect: {type(exc).__name__}: {exc}"],
        }
    with connection as db:
        conn = db.conn
        tables = _tables(conn)
        for name in kinds:
            try:
                runs.extend(_select_kind(conn, name, tables, limit=limit, **filters))
            except sqlite3.Error as exc:
                errors.append(f"{RUN_KINDS[name].table}: {type(exc).__name__}: {exc}")
        for spec in RUN_KINDS.values():
            if spec.table in tables and "status" in _columns(conn, spec.table):
                statuses.update(
                    str(row[0])
                    for row in conn.execute(
                        f"SELECT DISTINCT status FROM {spec.table} WHERE status IS NOT NULL AND status != ''"
                    )
                )
    runs.sort(key=lambda item: str(item.get("created_at") or ""), reverse=True)
    return {"runs": runs[:limit], "status_options": sorted(statuses), "errors": errors}


def _artifact_ids_of_experiment(
    conn: sqlite3.Connection, tables: set[str], experiment_id: str
) -> set[str]:
    found: set[str] = set()
    for table in _ARTIFACT_RECORDING_TABLES:
        if table not in tables or not {"experiment_id", "artifact_id"} <= _columns(conn, table):
            continue
        found.update(
            str(row[0])
            for row in conn.execute(
                f"SELECT DISTINCT artifact_id FROM {table} WHERE experiment_id = ? AND artifact_id IS NOT NULL",
                [experiment_id],
            )
        )
    return {item for item in found if item.strip()}


def _quality_events(
    conn: sqlite3.Connection, tables: set[str], artifact_ids: Iterable[str]
) -> list[dict[str, Any]]:
    ids = sorted(set(artifact_ids))
    if not ids or "data_quality_events" not in tables:
        return []
    if "artifact_id" not in _columns(conn, "data_quality_events"):
        return []
    marks = ",".join("?" for _ in ids)
    rows = conn.execute(
        f"SELECT * FROM data_quality_events WHERE artifact_id IN ({marks})", ids
    ).fetchall()
    return [_row_dict(row) for row in rows]


def load_run_detail(
    *, repo_root: str | Path | None = None, kind: str, row_id: str
) -> dict[str, Any]:
    """The detail pane for one master-list row: the row, its run, its artifacts.

    A row belongs to the run named by its ``experiment_id``. The run's
    artifacts are every catalog row whose artifact_id a typed row of that run
    recorded, or whose declared run_id is the run's id, plus one hop through
    the run ids those artifacts declare
    (``data_library_queries.query_run_artifacts``). Data-quality events
    flagging one of those artifacts are returned with them.
    """
    root = find_repo_root(repo_root)
    detail: dict[str, Any] = {
        "found": False,
        "kind": kind,
        "row_id": row_id,
        "row": {},
        "experiment_id": "",
        "experiment": {},
        "artifact_ids": [],
        "artifacts": [],
        "quality_events": [],
        "errors": [],
    }
    spec = RUN_KINDS.get(kind)
    if spec is None or not str(row_id or "").strip():
        detail["errors"].append(f"unknown run {kind!r} / {row_id!r}")
        return detail
    try:
        connection = _connect(root)
    except Exception as exc:
        detail["errors"].append(f"connect: {type(exc).__name__}: {exc}")
        return detail
    with connection as db:
        conn = db.conn
        tables = _tables(conn)
        if spec.table not in tables or spec.id_column not in _columns(conn, spec.table):
            detail["errors"].append(f"{spec.table} does not exist")
            return detail
        found = conn.execute(
            f"SELECT * FROM {spec.table} WHERE {spec.id_column} = ?", [row_id]
        ).fetchone()
        if found is None:
            detail["errors"].append(f"no {spec.table} row {row_id!r}")
            return detail
        row = _row_dict(found)
        row_eval = evaluation_source_of(row)
        if row_eval:
            row["evaluation_source"] = row_eval
        experiment_id = str((row_id if kind == "experiment" else row.get("experiment_id")) or "")
        artifact_ids = {str(row.get("artifact_id") or "").strip()} - {""}
        experiment: dict[str, Any] = {}
        if experiment_id:
            artifact_ids |= _artifact_ids_of_experiment(conn, tables, experiment_id)
            if "experiment_runs" in tables and "experiment_id" in _columns(conn, "experiment_runs"):
                exp_row = conn.execute(
                    "SELECT * FROM experiment_runs WHERE experiment_id = ?", [experiment_id]
                ).fetchone()
                experiment = _row_dict(exp_row) if exp_row is not None else {}
        detail["quality_events"] = _quality_events(conn, tables, artifact_ids)

    from services.data_catalog.data_library_queries import query_run_artifacts

    try:
        artifacts = query_run_artifacts(
            _catalog_store(root), [experiment_id] if experiment_id else [], artifact_ids
        )
    except sqlite3.Error as exc:
        artifacts = []
        detail["errors"].append(f"data_artifacts: {type(exc).__name__}: {exc}")
    detail.update(
        found=True,
        row=row,
        experiment_id=experiment_id,
        experiment=experiment,
        artifact_ids=sorted(artifact_ids),
        artifacts=artifacts,
    )
    return detail


# ---------------------------------------------------------------------------
# The whole tab: health, counts and the master list in one payload
# ---------------------------------------------------------------------------

#: Count reported for a table that does not exist, as distinct from an
#: existing-but-empty table (a real 0). bd ReEquity-e9s.1. Same sentinel as
#: migrations.quant_table_counts (AGENTS.md rule 6): on a fresh install the
#: schema has never been migrated, and ten reassuring zeroes would hide that.
MISSING_TABLE = -1


@dataclass
class ExperimentsPayload:
    """Everything the Experiments tab renders on refresh."""

    status: str
    backend: str
    repo_root: str
    #: Row count per quant table (MISSING_TABLE for an absent table).
    counts: dict[str, int]
    #: Data Catalog counts, plus how many artifacts are tied to a run.
    catalog_counts: dict[str, int]
    runs: list[dict[str, Any]]
    status_options: list[str]
    errors: list[str]
    message: str
    #: Distinct symbols referenced by the runs (``count_run_symbols``).
    run_symbol_count: int = MISSING_TABLE

    def to_dict(self) -> dict[str, Any]:
        from dataclasses import asdict

        return asdict(self)


def _sqlite_catalog_path(repo_root: Path) -> Path | None:
    """The SQLite file this call would read, or None if it cannot be resolved."""
    try:
        from services.database.config import load_database_config

        configured = load_database_config(repo_root=str(repo_root)).sqlite_path
    except Exception:
        return None
    return Path(configured) if configured else None


def _count_table(conn: Any, table: str) -> tuple[int, str | None]:
    """Row count of ``table``, or ``(MISSING_TABLE, reason)`` when it is absent."""
    try:
        return int(conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]), None
    except Exception as exc:
        return MISSING_TABLE, f"{table}: {type(exc).__name__}: {exc}"


def _quant_counts(repo_root: Path) -> tuple[dict[str, int], list[str]]:
    counts = {table: MISSING_TABLE for table in QUANT_TABLES}
    errors: list[str] = []
    with _connect(repo_root) as db:
        for table in QUANT_TABLES:
            counts[table], error = _count_table(db.conn, table)
            if error:
                errors.append(error)
    return counts, errors


def count_run_symbols(conn: sqlite3.Connection) -> int:
    """Distinct symbols the runs reference, across every run kind.

    The Symbols tile (bd ReEquity-3x0). It used to show the ``symbols``
    table's row count, but nothing on the run path fills that table: runs
    record their symbols in their own rows, read through ``symbols_of``.
    MISSING_TABLE when no run table with a symbol column exists, so a fresh
    install reads "not created" rather than a reassuring 0.
    """
    tables = _tables(conn)
    found: set[str] = set()
    any_table = False
    for spec in RUN_KINDS.values():
        if not spec.symbol_column or spec.table not in tables:
            continue
        if spec.symbol_column not in _columns(conn, spec.table):
            continue
        any_table = True
        for (value,) in conn.execute(
            f"SELECT DISTINCT {spec.symbol_column} FROM {spec.table} "
            f"WHERE {spec.symbol_column} IS NOT NULL AND {spec.symbol_column} != ''"
        ):
            found.update(symbols_of(spec, value))
    return len(found) if any_table else MISSING_TABLE


def _run_symbol_count(repo_root: Path) -> int:
    with _connect(repo_root) as db:
        return count_run_symbols(db.conn)


def _catalog_counts(repo_root: Path) -> dict[str, int]:
    store = _catalog_store(repo_root)
    counts = dict(store.counts())
    attached = 0
    if "data_artifacts" in store.tables():
        with store.session() as conn:
            attached = int(
                conn.execute(
                    "SELECT COUNT(*) FROM data_artifacts "
                    "WHERE artifact_type != 'catalog_internal' AND COALESCE(run_id, '') != ''"
                ).fetchone()[0]
            )
    counts["artifacts_tied_to_a_run"] = attached
    return counts


def load_experiments(
    *,
    repo_root: str | Path | None = None,
    kind: str = "",
    symbol: str = "",
    strategy: str = "",
    status: str = "",
    date_from: str = "",
    date_to: str = "",
    limit: int = 100,
) -> ExperimentsPayload:
    """Health, counts and the filtered master list. Never raises; never writes.

    A missing research database is an expected state on a fresh install, not
    a crash: it degrades to WARN with every count MISSING_TABLE. The read is
    ``mode=ro``, so it raises instead of planting a zero-byte catalog
    (bd ReEquity-bx7) and is caught here.
    """
    root = find_repo_root(repo_root)
    missing = {table: MISSING_TABLE for table in QUANT_TABLES}
    try:
        counts, errors = _quant_counts(root)
    except Exception as exc:
        catalog = _sqlite_catalog_path(root)
        if catalog is not None and not catalog.exists():
            return ExperimentsPayload(
                "WARN",
                SQLITE,
                str(root),
                missing,
                {},
                [],
                [],
                [
                    f"No research database at {catalog}. "
                    "Nothing has been recorded yet, so there is nothing to show.",
                    f"connect: {type(exc).__name__}: {exc}",
                ],
                "No research database yet.",
            )
        import traceback

        return ExperimentsPayload(
            "FAIL",
            SQLITE,
            str(root),
            missing,
            {},
            [],
            [],
            [f"{type(exc).__name__}: {exc}", traceback.format_exc(limit=8)],
            "Experiments could not connect.",
        )

    listed = list_runs(
        repo_root=root,
        kind=kind,
        symbol=symbol,
        strategy=strategy,
        status=status,
        date_from=date_from,
        date_to=date_to,
        limit=limit,
    )
    errors.extend(listed["errors"])
    try:
        catalog_counts = _catalog_counts(root)
    except Exception as exc:
        catalog_counts = {}
        errors.append(f"data catalog: {type(exc).__name__}: {exc}")
    try:
        run_symbol_count = _run_symbol_count(root)
    except Exception as exc:
        run_symbol_count = MISSING_TABLE
        errors.append(f"run symbols: {type(exc).__name__}: {exc}")
    status_text = "PASS" if not errors else "WARN"
    return ExperimentsPayload(
        status_text,
        SQLITE,
        str(root),
        counts,
        catalog_counts,
        listed["runs"],
        listed["status_options"],
        errors[:25],
        "Experiments loaded." if status_text == "PASS" else "Loaded with warnings.",
        run_symbol_count,
    )
