"""A catalog scan must not re-hash a file it has already seen unchanged.

bd ReEquity-5ut.7. ``scanner._sha256`` read every byte of every file on every
scan, and the only use of mtime in the package was to RECORD it -- nothing ever
compared the stored ``(size, mtime)`` against the current one. ``Live/data``
accumulates replay caches, Auto Lab run bundles and market bars, so the cost of
a scan grew without bound.

These tests count ``_sha256`` CALLS rather than timing the scan. A timing test
would pass against a short-circuit that never fires (comparing a float
``st_mtime`` against the stored ISO string can never match, which would make
the skip a silent no-op), and it would be flaky on a loaded machine.

ISOLATION: every scan here runs against a TemporaryDirectory. The real catalog
at ``Live/data/catalog/data_catalog.sqlite`` is never opened
(bd ReEquity-5ut.5).
"""
from __future__ import annotations

import os
import tempfile
from pathlib import Path

import pytest

from services.data_catalog import scanner
from services.data_catalog.scanner import scan_data_folder
from services.data_catalog.storage import DataCatalogStore, default_data_catalog_paths


class _HashCounter:
    """Wrap scanner._sha256 so the real digest is still produced.

    Replacing it with a stub would change what the catalog stores, so a later
    scan would be comparing against a fabricated row. Count, delegate, return.
    """

    def __init__(self, monkeypatch):
        self.paths: list[str] = []
        real = scanner._sha256

        def counting(path: Path) -> str:
            self.paths.append(str(path))
            return real(path)

        monkeypatch.setattr(scanner, "_sha256", counting)

    @property
    def count(self) -> int:
        return len(self.paths)

    def reset(self) -> None:
        self.paths.clear()


@pytest.fixture
def tree():
    """A throwaway Live/ tree with three catalogable files and its own store."""
    with tempfile.TemporaryDirectory() as tmp:
        live = Path(tmp) / "Live"
        exports = live / "data" / "exports"
        reports = live / "data" / "reports"
        exports.mkdir(parents=True)
        reports.mkdir(parents=True)
        (exports / "packet.json").write_text('{"a": 1}')
        (exports / "bars.csv").write_text("time,close\n1,100\n")
        (reports / "note.md").write_text("# Heading\n\nbody\n")

        db_path = default_data_catalog_paths(live)["db_path"]
        db_path.parent.mkdir(parents=True, exist_ok=True)
        store = DataCatalogStore(db_path)
        assert str(db_path).startswith(tmp), f"test escaped its temp dir: {db_path}"
        yield live, store


class TestRehashIsNotRepeated:
    def test_first_scan_hashes_every_file(self, tree, monkeypatch):
        live, store = tree
        counter = _HashCounter(monkeypatch)

        result = scan_data_folder(live, store=store)

        assert result["files_indexed"] == 3, result
        assert counter.count == 3, (
            f"first scan hashed {counter.count} files, expected 3: "
            f"{counter.paths}"
        )

    def test_second_scan_hashes_nothing(self, tree, monkeypatch):
        """The defect, stated as a measurement.

        Before the short-circuit this asserted 0 and got 3.
        """
        live, store = tree
        counter = _HashCounter(monkeypatch)

        scan_data_folder(live, store=store)
        counter.reset()
        second = scan_data_folder(live, store=store)

        assert counter.count == 0, (
            f"the second scan re-hashed {counter.count} unchanged file(s): "
            f"{counter.paths}. A file whose (size, mtime) still matches the "
            "stored row must not be read again (bd ReEquity-5ut.7)."
        )
        assert second["files_unchanged"] == 3, second
        assert second["files_indexed"] == 0, second
        assert second["status"] == "PASS", second.get("errors")

    def test_an_edited_file_is_rehashed(self, tree, monkeypatch):
        """The other direction: the skip must not strand a changed file."""
        live, store = tree
        counter = _HashCounter(monkeypatch)

        scan_data_folder(live, store=store)
        target = live / "data" / "exports" / "packet.json"
        target.write_text('{"a": 1, "b": 2}')
        counter.reset()
        result = scan_data_folder(live, store=store)

        assert counter.count == 1, (
            f"an edited file produced {counter.count} hash call(s), expected "
            f"exactly 1: {counter.paths}"
        )
        assert counter.paths == [str(target)], counter.paths
        assert result["files_indexed"] == 1, result
        assert result["files_unchanged"] == 2, result

    def test_a_touched_file_is_rehashed(self, tree, monkeypatch):
        """mtime moving with the size unchanged is still a change.

        The catalog cannot know the bytes are the same without reading them,
        which is exactly what it must do here.
        """
        live, store = tree
        counter = _HashCounter(monkeypatch)

        scan_data_folder(live, store=store)
        target = live / "data" / "reports" / "note.md"
        future = target.stat().st_mtime + 120
        os.utime(target, (future, future))
        counter.reset()
        result = scan_data_folder(live, store=store)

        assert counter.paths == [str(target)], (
            f"touching a file produced hash calls {counter.paths}, expected "
            f"exactly [{str(target)!r}]"
        )
        assert result["files_indexed"] == 1, result

    def test_a_same_mtime_edit_is_rehashed(self, tree, monkeypatch):
        """Size is part of the key, not mtime alone.

        An extracted archive, a restore from backup, or two writes inside the
        filesystem's timestamp granularity all change content while leaving
        mtime where it was. mtime alone would declare such a file unchanged
        forever.
        """
        live, store = tree
        counter = _HashCounter(monkeypatch)

        scan_data_folder(live, store=store)
        target = live / "data" / "exports" / "bars.csv"
        original = target.stat().st_mtime
        target.write_text("time,close\n1,100\n2,101\n")
        os.utime(target, (original, original))
        assert target.stat().st_mtime == original, "failed to stage a same-mtime edit"
        counter.reset()
        result = scan_data_folder(live, store=store)

        assert counter.paths == [str(target)], (
            f"a same-mtime edit produced hash calls {counter.paths}, expected "
            f"exactly [{str(target)!r}]. Size must be part of the "
            "short-circuit key (bd ReEquity-5ut.7)."
        )
        assert result["files_indexed"] == 1, result


class TestDerivedFieldsSurviveTheSkip:
    def test_a_changed_file_updates_its_derived_fields(self, tree):
        """Skipping the hash must not skip a re-index of a changed file."""
        live, store = tree
        scan_data_folder(live, store=store)
        target = live / "data" / "exports" / "packet.json"
        target.write_text('{"a": 1, "b": 2, "c": 3}')
        scan_data_folder(live, store=store)

        with store.session() as conn:
            row = dict(
                conn.execute(
                    "SELECT * FROM data_artifacts WHERE file_name = 'packet.json'"
                ).fetchone()
            )
            payload = dict(
                conn.execute(
                    "SELECT * FROM artifact_json_payloads WHERE artifact_id = ?",
                    (row["artifact_id"],),
                ).fetchone()
            )

        assert row["size_bytes"] == target.stat().st_size
        assert row["sha256"] == scanner._sha256(target)
        assert "c" in payload["top_level_keys_json"], payload

    def test_an_unchanged_file_keeps_its_modified_at(self, tree):
        """modified_at/indexed_at semantics are unchanged by the skip.

        These two columns were hardcoded to "" once before, which collapsed the
        Data Library's ORDER BY to alphabetical (bd ReEquity-5ut.4). A skip
        that blanked them would do the same damage by a different route.
        """
        live, store = tree
        scan_data_folder(live, store=store)
        with store.session() as conn:
            before = {
                r["file_name"]: (r["modified_at"], r["indexed_at"])
                for r in conn.execute(
                    "SELECT file_name, modified_at, indexed_at FROM data_artifacts"
                )
            }
        scan_data_folder(live, store=store)
        with store.session() as conn:
            after = {
                r["file_name"]: (r["modified_at"], r["indexed_at"])
                for r in conn.execute(
                    "SELECT file_name, modified_at, indexed_at FROM data_artifacts"
                )
            }

        assert after == before, (before, after)
        for name, (modified_at, indexed_at) in after.items():
            assert modified_at, f"{name} has empty modified_at after a rescan"
            assert indexed_at, f"{name} has empty indexed_at after a rescan"

    def test_a_missing_preview_row_forces_a_rehash(self, tree, monkeypatch):
        """A fingerprint match is not enough if the preview never landed.

        The artifact row can be present while its payload row is not -- an
        earlier scan that errored mid-file, or a catalog restored without its
        payload tables. Skipping those files would leave the preview pane
        permanently empty with no way to rebuild it.
        """
        live, store = tree
        counter = _HashCounter(monkeypatch)
        scan_data_folder(live, store=store)
        with store.session() as conn:
            conn.execute("DELETE FROM artifact_json_payloads")
        counter.reset()

        result = scan_data_folder(live, store=store)

        assert len(counter.paths) == 1, counter.paths
        assert counter.paths[0].endswith("packet.json"), counter.paths
        assert result["files_indexed"] == 1, result
        with store.session() as conn:
            assert conn.execute(
                "SELECT COUNT(*) FROM artifact_json_payloads"
            ).fetchone()[0] == 1
