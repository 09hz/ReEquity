
from __future__ import annotations

from dataclasses import dataclass, asdict
from pathlib import Path
from typing import Any
import json
import os
import traceback

# ONE definition, owned by the module that creates the tables. This was a
# second copy of the same list; two lists for one concept is AGENTS.md rule 6,
# and they would drift the moment a table was added or dropped — which is
# exactly what bd ReEquity-e9s.1 did.
from services.quant_schema.migrations import QUANT_TABLES

SECTION_SPECS = {
    "recent_experiments": ("experiment_runs", "created_at DESC"),
    "recent_strategies": ("strategy_runs", "created_at DESC"),
    "best_backtests": ("backtest_runs", "COALESCE(sharpe, -999999) DESC, created_at DESC"),
    "walk_forward_runs": ("walk_forward_runs", "created_at DESC"),
    "universe_runs": ("universe_runs", "created_at DESC"),
    "data_quality_events": ("data_quality_events", "created_at DESC"),
}

@dataclass
class QuantDashboardPayload:
    status: str
    backend: str
    repo_root: str
    counts: dict[str, int]
    sections: dict[str, list[dict[str, Any]]]
    errors: list[str]
    message: str

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

def find_repo_root(start: str | Path | None = None) -> Path:
    p = Path(start or Path.cwd()).resolve()
    for c in [p, *p.parents]:
        if (c / "Live" / "app.py").exists():
            return c
        if c.name.lower() == "live" and (c / "app.py").exists():
            return c.parent
    return p

def _preferred_backend(value: str | None = None) -> str:
    val = (value or "").strip().lower()
    if val in {"sqlite", "postgres"}:
        return val
    env_backend = os.environ.get("ALGOTRADER_DB_BACKEND", "").strip().lower()
    return "postgres" if env_backend in {"postgres", "postgresql"} else "sqlite"

def _connect(repo_root: Path, backend: str):
    from services.database.config import load_database_config
    try:
        from services.database.backend import connect_database
    except Exception:
        from services.database.connections import connect_database  # type: ignore
    # read_only=True: this module is a screen loader and must never create the
    # database it reads. sqlite3.connect(path) creates an empty file when the
    # path is absent, which planted a zero-byte data_catalog.sqlite on every
    # fresh install and defeated the existence guard in
    # data_library_self_test.py (bd ReEquity-bx7 / bd ReEquity-34h).
    return connect_database(
        load_database_config(repo_root=str(repo_root), backend=backend),
        read_only=True,
    )

def _raw_connection(db: Any) -> Any:
    for attr in ["conn", "connection", "_conn", "_connection"]:
        if hasattr(db, attr):
            return getattr(db, attr)
    return db

def _rollback(conn: Any) -> None:
    try:
        conn.rollback()
    except Exception:
        pass

def _execute(conn: Any, sql: str):
    if hasattr(conn, "execute"):
        return conn.execute(sql)
    cur = conn.cursor()
    cur.execute(sql)
    return cur

def _rows_to_dicts(cursor: Any) -> list[dict[str, Any]]:
    cols = [str(item[0]) for item in (getattr(cursor, "description", None) or [])]
    out = []
    for row in cursor.fetchall():
        if isinstance(row, dict):
            data = dict(row)
        elif hasattr(row, "keys"):
            try:
                data = {key: row[key] for key in row.keys()}
            except Exception:
                data = dict(row)
        else:
            data = {cols[i]: value for i, value in enumerate(row)} if cols else {"value": row}
        _lift_evaluation_source(data)
        out.append({str(k): (v if isinstance(v, (str, int, float, bool)) or v is None else str(v)) for k, v in data.items()})
    return out


def _lift_evaluation_source(row: dict[str, Any]) -> None:
    """Copy ``evaluation_source`` out of ``metrics_json`` onto the row itself.

    bd ReEquity-7ti.4: the Research Loop records whether a backtest or
    walk-forward row came from the real engine or from the proxy, but only
    inside the ``metrics_json`` blob, which the dashboard shows (if at all) as
    truncated text. Lifting it to a real column is what lets the table show it
    and badge the proxy rows. Rows without it are left untouched, so tables
    that never carry provenance do not grow an empty column.
    """
    if row.get("evaluation_source"):
        return
    metrics = row.get("metrics_json")
    if isinstance(metrics, (str, bytes)):  # SQLite returns text; PostgreSQL JSONB a dict
        try:
            metrics = json.loads(metrics)
        except ValueError:
            return
    if isinstance(metrics, dict) and metrics.get("evaluation_source"):
        row["evaluation_source"] = str(metrics["evaluation_source"])

#: Count reported for a table that does not exist, as distinct from an
#: existing-but-empty table (which is a real 0). bd ReEquity-e9s.1.
#:
#: Matches the convention already used by migrations.quant_table_counts rather
#: than inventing a second sentinel for one concept (AGENTS.md rule 6).
#:
#: Why this matters: load_quant_dashboard never runs migrate_quant_schema, so
#: on a fresh install every count query hits a missing table. Returning 0 made
#: the dashboard render ten reassuring zeroes, and the user could not tell "no
#: research has run yet" from "the schema was never created".
MISSING_TABLE = -1


def _count_table(conn: Any, table: str) -> tuple[int, str | None]:
    try:
        row = _execute(conn, f"SELECT COUNT(*) AS count FROM {table}").fetchone()
        if isinstance(row, dict):
            return int(row.get("count", 0)), None
        if hasattr(row, "keys"):
            try:
                return int(row["count"]), None
            except Exception:
                pass
        return int(row[0]), None
    except Exception as exc:
        _rollback(conn)
        return MISSING_TABLE, f"{table}: {type(exc).__name__}: {exc}"

def _select_rows(conn: Any, table: str, *, order_by: str | None, limit: int) -> tuple[list[dict[str, Any]], str | None]:
    ordered_sql = f"SELECT * FROM {table} ORDER BY {order_by} LIMIT {int(limit)}" if order_by else f"SELECT * FROM {table} LIMIT {int(limit)}"
    try:
        return _rows_to_dicts(_execute(conn, ordered_sql)), None
    except Exception as first_exc:
        _rollback(conn)
        try:
            return _rows_to_dicts(_execute(conn, f"SELECT * FROM {table} LIMIT {int(limit)}")), None
        except Exception as second_exc:
            _rollback(conn)
            return [], f"{table}: {type(second_exc).__name__}: {second_exc}; ordered_query_error={type(first_exc).__name__}: {first_exc}"

def _sqlite_catalog_path(repo_root: Path, backend: str) -> Path | None:
    """The SQLite file this call would read, or None for non-SQLite backends."""
    if backend != "sqlite":
        return None
    try:
        from services.database.config import load_database_config

        configured = load_database_config(repo_root=str(repo_root), backend=backend).sqlite_path
    except Exception:
        return None
    return Path(configured) if configured else None


def load_quant_dashboard(*, repo_root: str | Path | None = None, backend: str | None = None, limit: int = 10) -> QuantDashboardPayload:
    root = find_repo_root(repo_root)
    selected_backend = _preferred_backend(backend)
    limit = max(1, min(int(limit or 10), 100))
    errors: list[str] = []
    # Seeded as MISSING rather than 0: if the connection fails outright we must
    # not claim every table exists and is empty.
    counts = {table: MISSING_TABLE for table in QUANT_TABLES}
    sections = {key: [] for key in SECTION_SPECS}

    # Connecting is separated from querying so that "there is no database yet"
    # can be told apart from "the database is there but broken". The read is
    # read-only (see _connect), so an absent SQLite file now RAISES here
    # instead of being silently created — which is the whole point of
    # bd ReEquity-bx7. A fresh install is an expected state, not a crash, so it
    # degrades to the same honest WARN the missing-table path already produces.
    try:
        connection = _connect(root, selected_backend)
    except Exception as exc:
        catalog = _sqlite_catalog_path(root, selected_backend)
        if catalog is not None and not catalog.exists():
            return QuantDashboardPayload(
                "WARN",
                selected_backend,
                str(root),
                counts,
                sections,
                [
                    f"No research database at {catalog}. "
                    "Nothing has been recorded yet, so there is nothing to show.",
                    f"connect: {type(exc).__name__}: {exc}",
                ],
                "No research database yet.",
            )
        return QuantDashboardPayload(
            "FAIL",
            selected_backend,
            str(root),
            counts,
            sections,
            [f"{type(exc).__name__}: {exc}", traceback.format_exc(limit=8)],
            "Experiments could not connect.",
        )

    try:
        with connection as db:
            conn = _raw_connection(db)
            for table in QUANT_TABLES:
                count, error = _count_table(conn, table)
                counts[table] = count
                if error:
                    errors.append(error)
            for section, (table, order_by) in SECTION_SPECS.items():
                rows, error = _select_rows(conn, table, order_by=order_by, limit=limit)
                sections[section] = rows
                if error:
                    errors.append(error)
        status = "PASS" if not errors else "WARN"
        return QuantDashboardPayload(status, selected_backend, str(root), counts, sections, errors[:25], "Experiments loaded." if status == "PASS" else "Loaded with warnings.")
    except Exception as exc:
        return QuantDashboardPayload("FAIL", selected_backend, str(root), counts, sections, [f"{type(exc).__name__}: {exc}", traceback.format_exc(limit=8)], "Experiments could not connect.")

