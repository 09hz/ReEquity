from __future__ import annotations

import argparse
import json
import sqlite3
import uuid
from pathlib import Path

from .scanner import managed_artifact_id, path_artifact_id
from .storage import default_data_catalog_paths


# The tables that carry an artifact_id the scanner writes. Older catalogs may
# also hold artifact_csv_rows, symbol_universe_snapshots and experiment_runs;
# nothing ever wrote to them, so they are neither read nor re-keyed
# (bd ReEquity-5ut.9, see storage.COUNTED_TABLES).
_REFERENCES = (
    ("artifact_json_payloads", "artifact_id"),
    ("artifact_csv_datasets", "artifact_id"),
    ("markdown_documents", "artifact_id"),
)


def _row_counts(conn: sqlite3.Connection) -> dict[str, int]:
    tables = [table for table, _ in _REFERENCES]
    return {
        table: int(conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0])
        for table in tables
    }


def migrate_artifact_ids_to_paths(
    live_root: Path,
    *,
    db_path: Path | None = None,
    dry_run: bool = True,
) -> dict:
    """Re-key catalog artifacts and their references; do not write by default."""
    live_root = Path(live_root).resolve()
    db_path = Path(db_path or default_data_catalog_paths(live_root)["db_path"])
    if not db_path.is_file():
        raise FileNotFoundError(f"Data Catalog database does not exist: {db_path}")

    conn = sqlite3.connect(str(db_path))
    try:
        conn.row_factory = sqlite3.Row
        conn.execute("BEGIN")
        artifacts = conn.execute(
            "SELECT artifact_id, file_path FROM data_artifacts"
        ).fetchall()

        destinations: dict[str, str] = {}
        mapping: dict[str, str] = {}
        for artifact in artifacts:
            old_id = str(artifact["artifact_id"])
            stored_path = Path(artifact["file_path"])
            path = stored_path if stored_path.is_absolute() else live_root / stored_path
            new_id = managed_artifact_id(path) or path_artifact_id(path, live_root)
            prior_path = destinations.get(new_id)
            if prior_path is not None and prior_path != artifact["file_path"]:
                raise ValueError(
                    f"path-derived artifact id collision for {prior_path!r} "
                    f"and {artifact['file_path']!r}: {new_id}"
                )
            destinations[new_id] = str(artifact["file_path"])
            mapping[old_id] = new_id

        changes = {old_id: new_id for old_id, new_id in mapping.items() if old_id != new_id}
        counts_before = _row_counts(conn)
        if not dry_run and changes:
            temporary_ids = {
                old_id: f"__artifact_migration_{uuid.uuid4().hex}__"
                for old_id in changes
            }

            for old_id, temporary_id in temporary_ids.items():
                conn.execute(
                    "UPDATE data_artifacts SET artifact_id = ? WHERE artifact_id = ?",
                    (temporary_id, old_id),
                )
                for table, column in _REFERENCES:
                    conn.execute(
                        f"UPDATE {table} SET {column} = ? WHERE {column} = ?",
                        (temporary_id, old_id),
                    )

            for old_id, temporary_id in temporary_ids.items():
                new_id = changes[old_id]
                conn.execute(
                    "UPDATE data_artifacts SET artifact_id = ? WHERE artifact_id = ?",
                    (new_id, temporary_id),
                )
                for table, column in _REFERENCES:
                    conn.execute(
                        f"UPDATE {table} SET {column} = ? WHERE {column} = ?",
                        (new_id, temporary_id),
                    )

        counts_after = _row_counts(conn)
        if counts_before != counts_after:
            raise RuntimeError(
                f"artifact migration changed dependent row counts: "
                f"before={counts_before}, after={counts_after}"
            )

        if dry_run:
            conn.rollback()
        else:
            conn.commit()
        return {
            "dry_run": dry_run,
            "artifacts_seen": len(artifacts),
            "artifacts_changed": len(changes),
            "id_changes": changes,
            "dependent_row_counts_before": counts_before,
            "dependent_row_counts_after": counts_after,
        }
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def main() -> int:
    parser = argparse.ArgumentParser(description="Re-key Data Catalog ids by path.")
    parser.add_argument(
        "--live-root",
        type=Path,
        default=Path(__file__).resolve().parents[2],
    )
    parser.add_argument(
        "--apply",
        action="store_true",
        help="write the migration; without this flag the command is a dry run",
    )
    args = parser.parse_args()
    result = migrate_artifact_ids_to_paths(args.live_root, dry_run=not args.apply)
    print(json.dumps(result, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
