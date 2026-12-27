from __future__ import annotations

from pathlib import Path
import sqlite3
from contextlib import contextmanager
from typing import Iterator

from .models import dumps, utc_now_iso


SCHEMA = [
"""
CREATE TABLE IF NOT EXISTS data_artifacts (
  artifact_id TEXT PRIMARY KEY,
  artifact_type TEXT NOT NULL,
  file_path TEXT NOT NULL UNIQUE,
  file_name TEXT NOT NULL,
  extension TEXT NOT NULL,
  size_bytes INTEGER NOT NULL DEFAULT 0,
  sha256 TEXT NOT NULL,
  created_at TEXT,
  modified_at TEXT,
  indexed_at TEXT NOT NULL,
  source_module TEXT,
  symbol TEXT,
  theme TEXT,
  strategy_family TEXT,
  run_id TEXT,
  tags_json TEXT NOT NULL DEFAULT '[]',
  metadata_json TEXT NOT NULL DEFAULT '{}'
)
""",
"CREATE INDEX IF NOT EXISTS idx_data_artifacts_type ON data_artifacts(artifact_type)",
"CREATE INDEX IF NOT EXISTS idx_data_artifacts_ext ON data_artifacts(extension)",
"CREATE INDEX IF NOT EXISTS idx_data_artifacts_symbol ON data_artifacts(symbol)",
"""
CREATE TABLE IF NOT EXISTS artifact_json_payloads (
  artifact_id TEXT PRIMARY KEY,
  json_kind TEXT,
  top_level_keys_json TEXT NOT NULL DEFAULT '[]',
  preview_json TEXT NOT NULL DEFAULT '{}',
  payload_status TEXT NOT NULL DEFAULT 'preview_only',
  error TEXT
)
""",
"""
CREATE TABLE IF NOT EXISTS artifact_csv_datasets (
  artifact_id TEXT PRIMARY KEY,
  delimiter TEXT,
  headers_json TEXT NOT NULL DEFAULT '[]',
  row_count INTEGER NOT NULL DEFAULT 0,
  column_count INTEGER NOT NULL DEFAULT 0,
  sample_rows_json TEXT NOT NULL DEFAULT '[]',
  payload_status TEXT NOT NULL DEFAULT 'preview_only',
  error TEXT
)
""",
"""
CREATE TABLE IF NOT EXISTS markdown_documents (
  artifact_id TEXT PRIMARY KEY,
  title TEXT,
  headings_json TEXT NOT NULL DEFAULT '[]',
  preview_text TEXT,
  word_count INTEGER NOT NULL DEFAULT 0,
  line_count INTEGER NOT NULL DEFAULT 0
)
""",
"""
CREATE TABLE IF NOT EXISTS data_catalog_scan_runs (
  run_id TEXT PRIMARY KEY,
  started_at TEXT NOT NULL,
  completed_at TEXT,
  status TEXT NOT NULL,
  root_path TEXT NOT NULL,
  files_seen INTEGER NOT NULL DEFAULT 0,
  files_indexed INTEGER NOT NULL DEFAULT 0,
  files_skipped INTEGER NOT NULL DEFAULT 0,
  artifact_type_counts_json TEXT NOT NULL DEFAULT '{}',
  errors_json TEXT NOT NULL DEFAULT '[]'
)
""",
]


# Every table above has a writer in this package, so every count is real.
#
# Four more tables used to be created here and counted: artifact_csv_rows,
# experiment_runs, strategy_registry and symbol_universe_snapshots. No revision
# of the repo ever wrote to any of them, so the Data Library reported numbers
# that were zero by construction (bd ReEquity-5ut.9). They are no longer
# created, counted or read. Catalogs made before that still hold them, empty;
# they are deliberately left on disk -- dropping a table from a user's database
# is not worth the risk for four empty tables. Do not add them back here, or to
# migrations._REFERENCES, without a writer. The typed experiment_runs lives in
# services/quant_schema and is unrelated.
COUNTED_TABLES = (
    "data_artifacts",
    "artifact_json_payloads",
    "artifact_csv_datasets",
    "markdown_documents",
    "data_catalog_scan_runs",
)


# Which table holds the per-file preview for a given extension. The scanner
# writes these through upsert_json_preview / upsert_csv_preview /
# upsert_markdown; preview_artifact_ids() reads them back.
PREVIEW_TABLES = {
    "json": "artifact_json_payloads",
    "csv": "artifact_csv_datasets",
    "md": "markdown_documents",
}

# Set in a data_artifacts row's metadata_json once the scanner derived its
# run_id/strategy_family from the file's payload (bd ReEquity-5ut.13). Rows
# catalogued before that derivation existed lack it, so the scanner re-reads
# them once instead of leaving their keys empty until the file is next edited.
JOIN_KEYS_MARKER = "join_keys_read"


def default_data_catalog_paths(live_root: Path) -> dict[str, Path]:
    root = Path(live_root) / "data" / "catalog"
    return {"catalog_dir": root, "db_path": root / "data_catalog.sqlite"}


class DataCatalogStore:
    """The Data Catalog database.

    ``read_only=True`` is for the query layer -- any caller that only reads.
    Such a store touches nothing on disk: no parent directory, no schema DDL,
    no ``journal_mode`` pragma, and its connections use the ``mode=ro`` URI so
    a stray write raises instead of landing. An absent or zero-byte file, or
    one that lacks some catalog table, reads as empty (``tables()`` says which
    are present).

    WHY: the catalog file is shared. An Auto Lab Theme run creates it holding
    only the quant-schema tables, in rollback-journal mode. Opening it the
    writer's way to *read* it created five catalog tables and flipped the
    header to WAL -- a persistent change to the user's database from a call
    that promises to only read (bd ReEquity-ixx; the same class as
    bd ReEquity-34h / bx7, see services/database/backend.connect_database).
    Writers (the scanner, the scan job) keep the default.
    """

    def __init__(self, db_path: Path, *, read_only: bool = False):
        self.db_path = Path(db_path)
        self.read_only = read_only
        if read_only:
            return
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self.initialize()

    def tables(self) -> set[str]:
        """Names of the tables present in the database file, without creating it."""
        if not self.db_path.is_file() or self.db_path.stat().st_size == 0:
            return set()
        with self.session() as conn:
            return {
                row[0]
                for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")
            }

    def connect(self) -> sqlite3.Connection:
        if self.read_only:
            # as_uri() needs an absolute path and escapes spaces.
            conn = sqlite3.connect(f"{self.db_path.resolve().as_uri()}?mode=ro", uri=True)
            conn.row_factory = sqlite3.Row
            conn.execute("PRAGMA busy_timeout=20000")
            return conn
        conn = sqlite3.connect(str(self.db_path))
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys=ON")
        conn.execute("PRAGMA journal_mode=WAL")
        # WAL lets readers through a write transaction but not other WRITERS, and a
        # catalog scan now holds one connection for the whole walk. A backtest
        # finishing mid-scan would hit "database is locked" after SQLite's 5s
        # default; wait out a scan's commit batch instead of failing the run.
        conn.execute("PRAGMA busy_timeout=20000")
        return conn

    @contextmanager
    def session(self, conn: sqlite3.Connection | None = None) -> Iterator[sqlite3.Connection]:
        """One transaction: committed on success, rolled back on any exception.

        Given ``conn``, join the caller's session instead -- nothing is opened,
        committed or closed here. Every method below takes ``conn`` for this, so
        a scan can batch all its reads and writes into one transaction.
        """
        if conn is not None:
            yield conn
            return
        conn = self.connect()
        try:
            yield conn
            conn.commit()
        finally:
            conn.close()

    def initialize(self) -> None:
        with sqlite3.connect(str(self.db_path)) as conn:
            for stmt in SCHEMA:
                conn.execute(stmt)
            conn.commit()

    def upsert_artifact(self, row: dict, *, conn: sqlite3.Connection | None = None) -> None:
        cols = [
            "artifact_id", "artifact_type", "file_path", "file_name", "extension",
            "size_bytes", "sha256", "created_at", "modified_at", "indexed_at",
            "source_module", "symbol", "theme", "strategy_family", "run_id",
            "tags_json", "metadata_json",
        ]
        updates = ",".join(f"{c}=excluded.{c}" for c in cols if c != "artifact_id")
        with self.session(conn) as conn:
            conn.execute(
                f"INSERT INTO data_artifacts ({','.join(cols)}) VALUES ({','.join('?' for _ in cols)}) "
                f"ON CONFLICT(artifact_id) DO UPDATE SET {updates}",
                [row.get(c, "") for c in cols],
            )

    def upsert_json_preview(self, artifact_id: str, kind: str, keys: list[str], preview, error: str = "", *, conn: sqlite3.Connection | None = None) -> None:
        with self.session(conn) as conn:
            conn.execute(
                """
                INSERT INTO artifact_json_payloads VALUES (?, ?, ?, ?, ?, ?)
                ON CONFLICT(artifact_id) DO UPDATE SET
                json_kind=excluded.json_kind,
                top_level_keys_json=excluded.top_level_keys_json,
                preview_json=excluded.preview_json,
                payload_status=excluded.payload_status,
                error=excluded.error
                """,
                [artifact_id, kind, dumps(keys), dumps(preview), "preview_only", error],
            )

    def upsert_csv_preview(self, artifact_id: str, headers: list[str], rows: int, cols: int, sample: list[dict], error: str = "", delimiter: str = ",", *, conn: sqlite3.Connection | None = None) -> None:
        with self.session(conn) as conn:
            conn.execute(
                """
                INSERT INTO artifact_csv_datasets VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(artifact_id) DO UPDATE SET
                headers_json=excluded.headers_json,
                row_count=excluded.row_count,
                column_count=excluded.column_count,
                sample_rows_json=excluded.sample_rows_json,
                payload_status=excluded.payload_status,
                delimiter=excluded.delimiter,
                error=excluded.error
                """,
                [artifact_id, delimiter or ",", dumps(headers), int(rows), int(cols), dumps(sample), "preview_only", error],
            )

    def upsert_markdown(self, artifact_id: str, doc: dict, *, conn: sqlite3.Connection | None = None) -> None:
        with self.session(conn) as conn:
            conn.execute(
                """
                INSERT INTO markdown_documents VALUES (?, ?, ?, ?, ?, ?)
                ON CONFLICT(artifact_id) DO UPDATE SET
                title=excluded.title,
                headings_json=excluded.headings_json,
                preview_text=excluded.preview_text,
                word_count=excluded.word_count,
                line_count=excluded.line_count
                """,
                [
                    artifact_id,
                    doc.get("title", ""),
                    dumps(doc.get("headings", [])),
                    doc.get("preview_text", ""),
                    int(doc.get("word_count", 0)),
                    int(doc.get("line_count", 0)),
                ],
            )

    def record_scan(self, result: dict, *, conn: sqlite3.Connection | None = None) -> None:
        with self.session(conn) as conn:
            conn.execute(
                """
                INSERT INTO data_catalog_scan_runs VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(run_id) DO UPDATE SET
                completed_at=excluded.completed_at,
                status=excluded.status,
                files_seen=excluded.files_seen,
                files_indexed=excluded.files_indexed,
                files_skipped=excluded.files_skipped,
                artifact_type_counts_json=excluded.artifact_type_counts_json,
                errors_json=excluded.errors_json
                """,
                [
                    result["run_id"], result["started_at"], result["completed_at"],
                    result["status"], result["root_path"], result["files_seen"],
                    result["files_indexed"], result["files_skipped"],
                    dumps(result["artifact_type_counts"]), dumps(result["errors"]),
                ],
            )

    def artifact_fingerprints(self, *, conn: sqlite3.Connection | None = None) -> dict[str, dict]:
        """Return one cheap row per catalogued file, keyed by relative path.

        The scanner uses this to decide whether a file still matches what the
        catalog already holds, so an unchanged file is never re-hashed. Only
        the columns that participate in that decision are selected: reading
        metadata_json or the preview payloads back would cost more than the
        SHA256 this is meant to avoid.
        """
        columns = (
            "artifact_id", "file_path", "artifact_type", "size_bytes",
            "modified_at", "sha256", "source_module", "symbol", "theme",
            "tags_json",
            # One boolean out of metadata_json, computed in SQL so the column
            # itself is never read back. json_valid guards rows whose
            # metadata_json is not JSON: json_extract would fail the SELECT.
            f"CASE WHEN json_valid(metadata_json) "
            f"THEN json_extract(metadata_json, '$.{JOIN_KEYS_MARKER}') END "
            f"AS {JOIN_KEYS_MARKER}",
        )
        with self.session(conn) as conn:
            return {
                row["file_path"]: {
                    "artifact_id": row["artifact_id"],
                    "artifact_type": row["artifact_type"] or "",
                    "size_bytes": int(row["size_bytes"] or 0),
                    "modified_at": row["modified_at"] or "",
                    "sha256": row["sha256"] or "",
                    "source_module": row["source_module"] or "",
                    "symbol": row["symbol"] or "",
                    "theme": row["theme"] or "",
                    "tags_json": row["tags_json"] or "[]",
                    JOIN_KEYS_MARKER: bool(row[JOIN_KEYS_MARKER]),
                }
                for row in conn.execute(
                    f"SELECT {','.join(columns)} FROM data_artifacts"
                )
            }

    def preview_artifact_ids(self, *, conn: sqlite3.Connection | None = None) -> dict[str, set[str]]:
        """artifact_ids that already have a preview row, by file extension.

        A fingerprint match alone is not enough to skip a file: the artifact
        row can be present while its JSON/CSV/Markdown preview row is missing
        (an earlier scan that errored mid-file, or a catalog restored without
        its payload tables). Skipping such a file would leave the Data
        Library's preview pane permanently empty for it, with no way to
        rebuild short of deleting the row by hand.
        """
        out: dict[str, set[str]] = {}
        with self.session(conn) as conn:
            for extension, table in PREVIEW_TABLES.items():
                out[extension] = {
                    row["artifact_id"]
                    for row in conn.execute(f"SELECT artifact_id FROM {table}")
                }
        return out

    def counts(self) -> dict[str, int]:
        present = self.tables() if self.read_only else set(COUNTED_TABLES)
        out = {table: 0 for table in COUNTED_TABLES}
        if not present.intersection(COUNTED_TABLES):
            return out
        with self.session() as conn:
            for table in COUNTED_TABLES:
                if table in present:
                    out[table] = int(conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0])
        return out

    def health(self) -> dict:
        return {"db_path": str(self.db_path), "checked_at": utc_now_iso(), "counts": self.counts()}
