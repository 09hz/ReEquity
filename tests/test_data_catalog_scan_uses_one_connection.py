"""A catalog scan writes through one connection, in one transaction.

bd ReEquity-0nf. Every write in ``DataCatalogStore`` opened its own sqlite3
connection, so a scan paid two connection setups and two commits per file.

These tests count ``sqlite3.connect`` CALLS rather than timing the scan.

ISOLATION: every scan here runs against a TemporaryDirectory.
"""
from __future__ import annotations

import sqlite3
import tempfile
from pathlib import Path

import pytest

from services.data_catalog import scanner
from services.data_catalog.scanner import scan_data_folder
from services.data_catalog.storage import DataCatalogStore, default_data_catalog_paths


@pytest.fixture
def live_root():
    with tempfile.TemporaryDirectory() as tmp:
        yield Path(tmp) / "Live"


def _make_tree(live_root: Path, file_count: int) -> DataCatalogStore:
    """Cycle through every preview type so each per-file write path runs."""
    folder = live_root / "data" / "research"
    folder.mkdir(parents=True)
    contents = {"json": '{"a": 1}', "csv": "a,b\n1,2\n", "md": "# Title\n\nbody\n"}
    extensions = list(contents)
    for i in range(file_count):
        ext = extensions[i % len(extensions)]
        (folder / f"file_{i}.{ext}").write_text(contents[ext], encoding="utf-8")
    return DataCatalogStore(default_data_catalog_paths(live_root)["db_path"])


def _count_connects(monkeypatch) -> list[str]:
    opened: list[str] = []
    real = sqlite3.connect

    def counting(database, *args, **kwargs):
        opened.append(str(database))
        return real(database, *args, **kwargs)

    monkeypatch.setattr(sqlite3, "connect", counting)
    return opened


@pytest.mark.parametrize("file_count", [3, 30])
def test_scan_connect_count_does_not_scale_with_files(live_root, monkeypatch, file_count):
    store = _make_tree(live_root, file_count)
    opened = _count_connects(monkeypatch)

    result = scan_data_folder(live_root, store=store)

    assert result["status"] == "PASS", result["errors"]
    assert result["files_indexed"] == file_count
    assert len(opened) == 1, f"{len(opened)} connections for {file_count} files"

    counts = store.counts()
    assert counts["data_artifacts"] == file_count
    assert counts["artifact_json_payloads"] == file_count // 3
    assert counts["artifact_csv_datasets"] == file_count // 3
    assert counts["markdown_documents"] == file_count // 3
    assert counts["data_catalog_scan_runs"] == 1


class _Abort(BaseException):
    """Escapes the scanner's per-file ``except Exception``."""


def test_interrupted_scan_rolls_back_its_open_commit_batch(live_root, monkeypatch):
    """Aborting mid-batch leaves no half-written artifact rows behind.

    Scoped to the OPEN batch, not the whole scan: the scan commits every
    scanner._COMMIT_EVERY files so it cannot hold the catalog's write lock for the
    length of a full walk. Six files is one batch, so here the two coincide.
    """
    store = _make_tree(live_root, 6)

    class Reporter:
        calls = 0

        def set_progress(self, **_kwargs):
            pass

        def raise_if_cancelled(self):
            self.calls += 1
            if self.calls == 5:
                raise _Abort()

    with pytest.raises(_Abort):
        scan_data_folder(live_root, store=store, reporter=Reporter())

    counts = store.counts()
    assert {name: n for name, n in counts.items() if n} == {}


def test_a_scan_commits_in_bounded_batches(live_root, monkeypatch):
    """Rows become visible to OTHER connections before the scan ends.

    One transaction for the entire walk was the first shape of this fix, and it
    swapped connection churn for a write lock held for the whole scan -- minutes on
    a large tree, during which a finishing backtest gets "database is locked". A
    scan is idempotent, so a partial scan is recoverable; a blocked writer is not.

    Asserted through a second connection rather than by counting commit() calls,
    because visibility to another writer is the property that actually matters.
    """
    monkeypatch.setattr(scanner, "_COMMIT_EVERY", 2)
    store = _make_tree(live_root, 8)

    seen = []

    class Reporter:
        def set_progress(self, **_kwargs):
            pass

        def raise_if_cancelled(self):
            other = store.connect()
            try:
                seen.append(
                    other.execute("SELECT COUNT(*) FROM data_artifacts").fetchone()[0]
                )
            finally:
                other.close()

    scan_data_folder(live_root, store=store, reporter=Reporter())

    assert max(seen) > 0, (
        "no row was visible outside the scan's own connection until it finished, "
        "so the scan held the catalog's write lock for the whole walk"
    )
    assert store.counts()["data_artifacts"] == 8, "batching must not lose rows"


def test_one_failing_file_does_not_discard_the_others(live_root, monkeypatch):
    store = _make_tree(live_root, 6)
    real = scanner.parse_markdown

    def failing(path):
        if path.name == "file_2.md":
            raise OSError("unreadable")
        return real(path)

    monkeypatch.setattr(scanner, "parse_markdown", failing)

    result = scan_data_folder(live_root, store=store)

    assert result["status"] == "PASS_WITH_ERRORS"
    assert store.counts()["data_artifacts"] == 6
    assert store.counts()["markdown_documents"] == 1


def test_write_without_a_connection_commits_on_its_own(live_root, monkeypatch):
    store = _make_tree(live_root, 0)
    opened = _count_connects(monkeypatch)

    store.upsert_artifact({
        "artifact_id": "abc",
        "artifact_type": "data_file",
        "file_path": "data/x.txt",
        "file_name": "x.txt",
        "extension": "txt",
        "size_bytes": 1,
        "sha256": "0" * 64,
        "indexed_at": "2026-01-01T00:00:00+00:00",
    })

    assert len(opened) == 1
    assert store.counts()["data_artifacts"] == 1
