"""Tests for the Data Catalog scanner.

ISOLATION: every test scans a TemporaryDirectory, never the real Live/ tree.
The two legacy scripts in this package — `self_test.py` and
`data_library_self_test.py` — scan the real tree and write to the real
`Live/data/catalog/data_catalog.sqlite` (bd ReEquity-5ut.5). Do not copy that
pattern here.
"""
from __future__ import annotations

import os
import sqlite3
import tempfile
from datetime import datetime, timezone
from pathlib import Path

import pytest

from services.data_catalog.scanner import scan_data_folder
from services.data_catalog.storage import DataCatalogStore, default_data_catalog_paths


@pytest.fixture
def scanned_tree():
    """Build a throwaway Live/ tree with known files and scan it.

    Yields (result, rows_by_filename).
    """
    with tempfile.TemporaryDirectory() as tmp:
        live = Path(tmp) / "Live"
        (live / "data" / "reports").mkdir(parents=True)
        (live / "data" / "exports").mkdir(parents=True)

        (live / "data" / "reports" / "note.md").write_text("# Heading\n\nbody text\n")
        (live / "data" / "exports" / "packet.json").write_text('{"a": 1, "b": [2, 3]}')
        (live / "data" / "exports" / "bars.csv").write_text("time,close\n1,100\n2,101\n")

        # Give one file a known, distinctly old mtime so ordering is testable.
        old = datetime(2020, 6, 1, 12, 0, 0, tzinfo=timezone.utc).timestamp()
        os.utime(live / "data" / "reports" / "note.md", (old, old))

        # default_data_catalog_paths returns a DICT, not a tuple. Unpacking it
        # as a tuple silently yields its KEYS, which made an earlier version of
        # this test write a "catalog_dir" directory into the repo root instead
        # of the temp tree.
        paths = default_data_catalog_paths(live)
        db_path = paths["db_path"]
        db_path.parent.mkdir(parents=True, exist_ok=True)
        store = DataCatalogStore(db_path)
        result = scan_data_folder(live, store=store)

        # Prove the isolation held: the database must be inside the temp tree.
        assert str(db_path).startswith(tmp), f"test escaped its temp dir: {db_path}"

        # Read rows straight from SQLite: query_artifacts() lives in
        # data_library_queries, not on the store, and going direct keeps this
        # test focused on what the scanner WROTE.
        with sqlite3.connect(db_path) as conn:
            conn.row_factory = sqlite3.Row
            rows = {
                r["file_name"]: dict(r)
                for r in conn.execute("SELECT * FROM data_artifacts")
            }
        yield result, rows


class TestScanBasics:
    def test_scan_indexes_every_file(self, scanned_tree):
        result, rows = scanned_tree
        assert result["status"] in {"PASS", "PASS_WITH_ERRORS"}, result.get("errors")
        assert result["files_indexed"] >= 3
        assert {"note.md", "packet.json", "bars.csv"} <= set(rows)

    def test_paths_are_relative_to_live_root(self, scanned_tree):
        _, rows = scanned_tree
        for name, row in rows.items():
            assert not row["file_path"].startswith("/"), name
            assert "\\" not in row["file_path"], name


class TestTimestamps:
    """Regression guard for bd ReEquity-5ut.4.

    created_at and modified_at were hardcoded to "" even though the scanner had
    already taken a stat(). That made the Data Library's ORDER BY collapse, so
    "most recent artifact first" silently did not work.
    """

    def test_modified_at_is_populated(self, scanned_tree):
        _, rows = scanned_tree
        for name, row in rows.items():
            assert row["modified_at"], f"{name} has empty modified_at"

    def test_created_at_is_populated(self, scanned_tree):
        _, rows = scanned_tree
        for name, row in rows.items():
            assert row["created_at"], f"{name} has empty created_at"

    def test_timestamps_are_parseable_utc_iso(self, scanned_tree):
        _, rows = scanned_tree
        for name, row in rows.items():
            for field in ("created_at", "modified_at", "indexed_at"):
                parsed = datetime.fromisoformat(row[field])
                assert parsed.tzinfo is not None, f"{name}.{field} is not tz-aware"

    def test_known_old_mtime_round_trips(self, scanned_tree):
        """The file we backdated to 2020-06-01 must report that, not now()."""
        _, rows = scanned_tree
        parsed = datetime.fromisoformat(rows["note.md"]["modified_at"])
        assert parsed.year == 2020 and parsed.month == 6

    def test_ordering_by_modified_at_is_meaningful(self, scanned_tree):
        """The backdated file must sort last under the real query ordering.

        This is the behaviour the empty-string bug actually broke.
        """
        _, rows = scanned_tree
        by_mtime = sorted(rows.values(), key=lambda r: r["modified_at"], reverse=True)
        assert by_mtime[-1]["file_name"] == "note.md"


class TestPreviewExtraction:
    def test_markdown_json_csv_each_get_a_payload_row(self, scanned_tree):
        result, _ = scanned_tree
        counts = result["artifact_type_counts"]
        assert sum(counts.values()) == result["files_indexed"]
        assert any(k.endswith("_report") or k == "markdown_report" for k in counts), counts
