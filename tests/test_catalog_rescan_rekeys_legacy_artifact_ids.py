"""A rescan must re-key legacy artifact ids instead of colliding on file_path.

``data_artifacts`` has ``artifact_id`` as its PRIMARY KEY and ``file_path`` as
a UNIQUE column. Rows written before identity became path-addressed
(bd ReEquity-5ut.11) still carry the old content-derived id. The scanner now
computes the path-derived id for the same file, so ``upsert_artifact``'s
``ON CONFLICT(artifact_id)`` never fires -- the statement is an INSERT of a
*new* id for a path that is already present, and SQLite raises
``UNIQUE constraint failed: data_artifacts.file_path``.

Consequences, all of them silent:

* the scan ends ``PASS_WITH_ERRORS`` with one error per legacy row (197 on the
  owner's real catalog);
* the legacy row is never refreshed, so a JSON row's ``run_id`` is never
  derived from its payload;
* because ``attach_inferred_run_ids`` rests on a run id that some JSON row in
  the catalog DECLARES, a stale JSON row takes every run-less file beside it
  down with it -- the whole run directory stays unattached, and the
  Experiments tab shows the run with no artifacts.

``migrations.migrate_artifact_ids_to_paths`` is the correct re-key and it
re-keys the dependent tables with the artifact. This pins that the normal
rescan entry point RUNS it (AGENTS.md rule 4: correct code that nothing calls
is not integrated).
"""

from __future__ import annotations

import sqlite3
import tempfile
from pathlib import Path

from services.data_catalog.scanner import path_artifact_id, scan_data_folder
from services.data_catalog.storage import DataCatalogStore, default_data_catalog_paths

RUN_ID = "run_legacy_0001"
LEGACY_JSON_ID = "b" * 24
LEGACY_MARKDOWN_ID = "d" * 24


def _seed_legacy_catalog(live_root: Path) -> tuple[Path, Path, Path]:
    """A run directory whose two rows predate path-addressed identity."""
    run_dir = live_root / "data" / "autolab_runs" / RUN_ID
    run_dir.mkdir(parents=True)
    results = run_dir / "results.json"
    results.write_text(f'{{"run_id": "{RUN_ID}", "sharpe": 1.5}}')
    report = run_dir / "report.md"
    report.write_text("# Report\n\nA run-less Markdown file beside its results.\n")

    db_path = default_data_catalog_paths(live_root)["db_path"]
    store = DataCatalogStore(db_path)
    for artifact_id, path, artifact_type, extension in (
        (LEGACY_JSON_ID, results, "json_report", "json"),
        (LEGACY_MARKDOWN_ID, report, "markdown_report", "md"),
    ):
        store.upsert_artifact(
            {
                "artifact_id": artifact_id,
                "artifact_type": artifact_type,
                "file_path": f"data/autolab_runs/{RUN_ID}/{path.name}",
                "file_name": path.name,
                "extension": extension,
                "size_bytes": path.stat().st_size,
                "sha256": "c" * 64,
                # Empty, so the unchanged-since-last-scan short circuit cannot
                # skip the file and hide whether the upsert would have collided.
                "modified_at": "",
                "indexed_at": "2026-12-13T00:00:00+00:00",
                "run_id": "",
                "tags_json": "[]",
                "metadata_json": "{}",
            }
        )
    store.upsert_json_preview(LEGACY_JSON_ID, "object", ["run_id"], {"run_id": RUN_ID})
    store.upsert_markdown(LEGACY_MARKDOWN_ID, {"title": "Report", "headings": ["Report"]})
    return db_path, results, report


def _rows(db_path: Path) -> dict[str, dict]:
    with sqlite3.connect(db_path) as conn:
        conn.row_factory = sqlite3.Row
        return {
            row["file_path"]: dict(row)
            for row in conn.execute("SELECT file_path, artifact_id, run_id FROM data_artifacts")
        }


def _child_ids(db_path: Path, table: str) -> set[str]:
    with sqlite3.connect(db_path) as conn:
        return {row[0] for row in conn.execute(f"SELECT artifact_id FROM {table}")}


def test_rescan_rekeys_legacy_artifact_ids_without_collision() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        live_root = Path(tmp) / "Live"
        live_root.mkdir()
        db_path, results, report = _seed_legacy_catalog(live_root)

        result = scan_data_folder(live_root, store=DataCatalogStore(db_path))

        assert result["errors"] == [], (
            "the rescan collided on data_artifacts.file_path instead of "
            f"re-keying the legacy rows: {result['errors']}"
        )
        assert result["status"] == "PASS", result["status"]

        rows = _rows(db_path)
        json_key = f"data/autolab_runs/{RUN_ID}/results.json"
        markdown_key = f"data/autolab_runs/{RUN_ID}/report.md"

        # Re-keyed IN PLACE: one row per file, carrying the path-derived id.
        with sqlite3.connect(db_path) as conn:
            total = conn.execute("SELECT COUNT(*) FROM data_artifacts").fetchone()[0]
        assert total == 2, f"expected 2 rows for 2 files, found {total}"
        assert rows[json_key]["artifact_id"] == path_artifact_id(results, live_root)
        assert rows[markdown_key]["artifact_id"] == path_artifact_id(report, live_root)
        assert LEGACY_JSON_ID not in {row["artifact_id"] for row in rows.values()}
        assert LEGACY_MARKDOWN_ID not in {row["artifact_id"] for row in rows.values()}

        # The dependent rows followed their artifact rather than being orphaned.
        assert _child_ids(db_path, "artifact_json_payloads") == {
            path_artifact_id(results, live_root)
        }
        assert _child_ids(db_path, "markdown_documents") == {path_artifact_id(report, live_root)}

        # And because the JSON row could finally refresh, its declared run id
        # reached both it and the run-less Markdown file beside it.
        assert rows[json_key]["run_id"] == RUN_ID
        assert rows[markdown_key]["run_id"] == RUN_ID, (
            "the run_id backfill did not reach the legacy row"
        )


def test_rescan_rekey_leaves_managed_writer_ids_alone() -> None:
    """The quant-schema -> catalog join must survive the re-key.

    No table outside ``migrations._REFERENCES`` holds a reference to
    ``data_artifacts.artifact_id``:

    * ``experiment_runs`` ... ``universe_runs`` and ``data_quality_events``
      (services/quant_schema) record the ARTIFACT WRITER's id, which is what
      Experiments joins on (services/experiments/queries.py);
    * ``db_artifacts`` / ``db_json_payloads`` / ``db_csv_rows`` /
      ``db_csv_datasets`` (services/data_catalog/database_ingestion.py) are a
      separate id space -- ``_artifact_id`` there is the payload's own id, its
      sha256, or sha256 of the ABSOLUTE path -- and nothing joins them to
      ``data_artifacts``.

    The first of those is safe only because the re-key reuses the scanner's own
    precedence, ``managed_artifact_id(path) or path_artifact_id(...)``, so a
    managed artifact keeps the writer id the typed tables point at. That is the
    load-bearing part, and this pins it: break the precedence and the
    Experiments detail pane silently returns zero artifacts for every run.
    """
    with tempfile.TemporaryDirectory() as tmp:
        live_root = Path(tmp) / "Live"
        writer_id = "e" * 24
        managed = (
            live_root
            / "data"
            / "managed_artifacts"
            / "module"
            / "report"
            / f"2026-12-13T000000Z_report_{writer_id}.json"
        )
        managed.parent.mkdir(parents=True)
        managed.write_text(f'{{"run_id": "{RUN_ID}"}}')

        db_path = default_data_catalog_paths(live_root)["db_path"]
        store = DataCatalogStore(db_path)
        store.upsert_artifact(
            {
                "artifact_id": writer_id,
                "artifact_type": "json_report",
                "file_path": f"data/managed_artifacts/module/report/{managed.name}",
                "file_name": managed.name,
                "extension": "json",
                "size_bytes": managed.stat().st_size,
                "sha256": "c" * 64,
                "modified_at": "",
                "indexed_at": "2026-12-13T00:00:00+00:00",
                "tags_json": "[]",
                "metadata_json": "{}",
            }
        )

        result = scan_data_folder(live_root, store=DataCatalogStore(db_path))

        assert result["errors"] == [], result["errors"]
        rows = _rows(db_path)
        key = f"data/managed_artifacts/module/report/{managed.name}"
        assert rows[key]["artifact_id"] == writer_id
        assert rows[key]["artifact_id"] != path_artifact_id(managed, live_root)
        assert result["artifacts_rekeyed"] == 0, (
            "a managed artifact was re-keyed away from the writer id the "
            "quant-schema tables join on"
        )
