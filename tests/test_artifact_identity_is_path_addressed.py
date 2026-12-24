"""Path-addressed Data Catalog identity and safe migration regressions."""
from __future__ import annotations

import importlib.util
import sqlite3
import tempfile
from pathlib import Path

from services.data_catalog.scanner import (
    managed_artifact_id,
    path_artifact_id,
    scan_data_folder,
)
from services.data_catalog.storage import DataCatalogStore, default_data_catalog_paths


def _write_duplicate_files(live_root: Path) -> None:
    reports = live_root / "data" / "reports"
    reports.mkdir(parents=True)
    (reports / "report_run_001.json").write_bytes(b'{"same": true}')
    (reports / "report_run_002.json").write_bytes(b'{"same": true}')
    (reports / "different.json").write_bytes(b'{"different": true}')


def _scan(live_root: Path) -> tuple[dict, Path]:
    db_path = default_data_catalog_paths(live_root)["db_path"]
    store = DataCatalogStore(db_path)
    result = scan_data_folder(live_root, store=store)
    assert db_path.is_relative_to(live_root.parent), (
        f"test database escaped its TemporaryDirectory: {db_path}"
    )
    return result, db_path


def test_identical_contents_at_distinct_paths_keep_three_catalog_rows():
    with tempfile.TemporaryDirectory() as tmp:
        live_root = Path(tmp) / "Live"
        _write_duplicate_files(live_root)

        _, db_path = _scan(live_root)
        with sqlite3.connect(db_path) as conn:
            count = conn.execute("SELECT COUNT(*) FROM data_artifacts").fetchone()[0]
            file_names = {
                row[0] for row in conn.execute("SELECT file_name FROM data_artifacts")
            }

        assert count == 3, f"expected 3 catalog rows for 3 paths, found {count}"
        assert {"report_run_001.json", "report_run_002.json"} <= file_names


def test_reported_indexed_count_matches_catalog_rows():
    with tempfile.TemporaryDirectory() as tmp:
        live_root = Path(tmp) / "Live"
        _write_duplicate_files(live_root)

        result, db_path = _scan(live_root)
        with sqlite3.connect(db_path) as conn:
            actual_count = conn.execute(
                "SELECT COUNT(*) FROM data_artifacts"
            ).fetchone()[0]

        assert result["files_indexed"] == actual_count, (
            f"scan reports {result['files_indexed']} indexed files but "
            f"data_artifacts contains {actual_count} rows"
        )


def test_managed_artifact_keeps_writer_id_precedence():
    with tempfile.TemporaryDirectory() as tmp:
        live_root = Path(tmp) / "Live"
        writer_id = "a" * 24
        managed_file = (
            live_root
            / "data"
            / "managed_artifacts"
            / "module"
            / "report"
            / "2026-12-13T000000Z_report"
            f"_{writer_id}.json"
        )
        managed_file.parent.mkdir(parents=True)
        managed_file.write_text('{"managed": true}')

        _, db_path = _scan(live_root)
        with sqlite3.connect(db_path) as conn:
            row = conn.execute(
                "SELECT artifact_id FROM data_artifacts WHERE file_name = ?",
                (managed_file.name,),
            ).fetchone()

        assert row is not None, "managed artifact was not indexed"
        assert managed_artifact_id(managed_file) == writer_id
        assert row[0] == writer_id
        # Unconditional: this is the assertion that proves PRECEDENCE rather
        # than coincidence, so it must never be skipped. Importing at module
        # scope would make a rename a collection error, which is what we want --
        # a getattr guard here would let the check vanish silently.
        assert row[0] != path_artifact_id(managed_file, live_root)


def test_migration_preserves_children_and_dry_run_writes_nothing():
    migration_spec = importlib.util.find_spec("services.data_catalog.migrations")
    assert migration_spec is not None, (
        "Data Catalog path-id migration is missing"
    )
    from services.data_catalog.migrations import migrate_artifact_ids_to_paths
    from services.data_catalog.scanner import path_artifact_id

    with tempfile.TemporaryDirectory() as tmp:
        live_root = Path(tmp) / "Live"
        ordinary_file = live_root / "data" / "reports" / "report.json"
        ordinary_file.parent.mkdir(parents=True)
        ordinary_file.write_text('{"migration": true}')
        old_id = "b" * 24

        db_path = default_data_catalog_paths(live_root)["db_path"]
        store = DataCatalogStore(db_path)
        store.upsert_artifact({
            "artifact_id": old_id,
            "artifact_type": "json_report",
            "file_path": "data/reports/report.json",
            "file_name": ordinary_file.name,
            "extension": "json",
            "size_bytes": ordinary_file.stat().st_size,
            "sha256": "c" * 64,
            "indexed_at": "2026-12-13T00:00:00+00:00",
            "tags_json": "[]",
            "metadata_json": "{}",
        })
        store.upsert_json_preview(old_id, "object", ["migration"], {"migration": True})

        with sqlite3.connect(db_path) as conn:
            conn.execute(
                "INSERT INTO artifact_csv_datasets (artifact_id) VALUES (?)",
                (old_id,),
            )
            conn.execute(
                "INSERT INTO artifact_csv_rows (artifact_id, row_number, row_json) "
                "VALUES (?, ?, ?)",
                (old_id, 1, "{}"),
            )
            conn.execute(
                "INSERT INTO markdown_documents (artifact_id) VALUES (?)",
                (old_id,),
            )
            conn.execute(
                "INSERT INTO symbol_universe_snapshots "
                "(snapshot_id, universe_name, source_artifact_id) VALUES (?, ?, ?)",
                ("snapshot-1", "test", old_id),
            )
            conn.execute(
                "INSERT INTO experiment_runs (run_id, artifact_id) VALUES (?, ?)",
                ("run-1", old_id),
            )

        dependent_tables = (
            "artifact_json_payloads",
            "artifact_csv_datasets",
            "artifact_csv_rows",
            "markdown_documents",
            "symbol_universe_snapshots",
            "experiment_runs",
        )

        def snapshot():
            with sqlite3.connect(db_path) as conn:
                counts = {
                    table: conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]
                    for table in dependent_tables
                }
                artifact_ids = [
                    row[0] for row in conn.execute(
                        "SELECT artifact_id FROM data_artifacts"
                    )
                ]
                child_ids = {
                    table: [
                        row[0] for row in conn.execute(
                            f"SELECT {column} FROM {table}"
                        )
                    ]
                    for table, column in (
                        ("artifact_json_payloads", "artifact_id"),
                        ("artifact_csv_datasets", "artifact_id"),
                        ("artifact_csv_rows", "artifact_id"),
                        ("markdown_documents", "artifact_id"),
                        ("symbol_universe_snapshots", "source_artifact_id"),
                        ("experiment_runs", "artifact_id"),
                    )
                }
            return counts, artifact_ids, child_ids

        before_counts, before_artifact_ids, before_child_ids = snapshot()
        dry_result = migrate_artifact_ids_to_paths(live_root, dry_run=True)
        dry_counts, dry_artifact_ids, dry_child_ids = snapshot()
        assert before_counts == dry_counts
        assert before_artifact_ids == dry_artifact_ids
        assert before_child_ids == dry_child_ids
        assert dry_result["dependent_row_counts_before"] == before_counts
        assert dry_result["dependent_row_counts_after"] == before_counts
        assert dry_result["dry_run"] is True

        expected_id = path_artifact_id(ordinary_file, live_root)
        applied = migrate_artifact_ids_to_paths(live_root, dry_run=False)
        after_counts, after_artifact_ids, after_child_ids = snapshot()
        assert before_counts == after_counts
        assert applied["dependent_row_counts_before"] == before_counts
        assert applied["dependent_row_counts_after"] == after_counts
        assert old_id not in after_artifact_ids
        assert expected_id in after_artifact_ids
        for ids in after_child_ids.values():
            assert old_id not in ids
            assert expected_id in ids
