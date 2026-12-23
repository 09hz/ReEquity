"""The Data Library's catalog scan must not run on a Dash callback thread.

bd ReEquity-5ut.7, part 2. ``scan_data_folder`` was reached from
``data_library_queries.refresh_or_scan_catalog(do_scan=True)``, which the Data
Library's Rescan button called directly -- so the whole walk of ``Live/data``
ran synchronously inside the callback, with no progress, no cancel and no
timeout. ``Live/data`` accumulates replay caches, Auto Lab run bundles and
market bars, so the walk grows without bound.

ISOLATION: every scan here runs against a TemporaryDirectory
(bd ReEquity-5ut.5).
"""
from __future__ import annotations

import tempfile
import time
from pathlib import Path

import pytest

from services.data_catalog import data_library_queries
from services.data_catalog.data_library_queries import load_catalog_view
from services.data_catalog.scan_job_manager import (
    CatalogScanCancelled,
    CatalogScanJobManager,
    CatalogScanRequest,
    get_catalog_scan_job_manager,
    snapshot_to_store,
)
from services.data_catalog.scanner import scan_data_folder
from services.data_catalog.storage import DataCatalogStore, default_data_catalog_paths


def _wait_for(predicate, timeout: float = 10.0) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return True
        time.sleep(0.01)
    return False


@pytest.fixture
def live_tree():
    """A throwaway Live/ tree that find_live_root() will accept.

    find_live_root only accepts a directory named "Live" that contains app.py,
    so the marker file is what makes the synthetic root usable at all.
    """
    with tempfile.TemporaryDirectory() as tmp:
        live = Path(tmp) / "Live"
        live.mkdir(parents=True)
        (live / "app.py").write_text("# synthetic Live root marker\n")
        exports = live / "data" / "exports"
        exports.mkdir(parents=True)
        for index in range(6):
            (exports / f"packet_{index}.json").write_text(f'{{"i": {index}}}')
        assert str(live).startswith(tmp)
        yield live


class TestTheOldSynchronousPathIsGone:
    def test_load_catalog_view_takes_no_scan_argument(self):
        """The parameter is removed, not defaulted to False.

        AGENTS.md rule 4: the old path is deleted, not bypassed. A surviving
        do_scan=True would put the whole walk back on a callback thread for any
        caller that passed it.
        """
        import inspect

        params = inspect.signature(load_catalog_view).parameters
        assert "do_scan" not in params, sorted(params)
        assert not hasattr(data_library_queries, "refresh_or_scan_catalog")

    def test_the_queries_module_no_longer_imports_the_scanner(self):
        assert not hasattr(data_library_queries, "scan_data_folder")

    def test_reading_the_catalog_does_not_index_anything(self, live_tree):
        """The read path must stay a read path.

        Six JSON files sit under the synthetic Live/data. Loading the view must
        report zero of them, because nothing scanned.
        """
        result = load_catalog_view(live_root=live_tree, limit=25)
        assert result["artifacts"] == []
        assert result["counts"]["data_artifacts"] == 0, result["counts"]
        assert "scan_result" not in result


class TestScanRunsAsAJob:
    def test_start_scan_returns_before_the_scan_finishes(self, live_tree):
        manager = CatalogScanJobManager(max_concurrent_jobs=1, timeout_seconds=30.0)
        snapshot = manager.start_scan(CatalogScanRequest(live_root=str(live_tree)))

        assert snapshot.status in {"queued", "running"}, snapshot.status
        assert not snapshot.done

        assert _wait_for(lambda: manager.get(snapshot.job_id).done)
        final = manager.get(snapshot.job_id)
        assert final.status == "succeeded", final.error
        assert final.result_summary["files_indexed"] == 6, final.result_summary
        assert final.result_summary["status"] in {"PASS", "PASS_WITH_ERRORS"}

    def test_the_catalog_is_populated_by_the_job(self, live_tree):
        manager = CatalogScanJobManager(max_concurrent_jobs=1, timeout_seconds=30.0)
        snapshot = manager.start_scan(CatalogScanRequest(live_root=str(live_tree)))
        assert _wait_for(lambda: manager.get(snapshot.job_id).done)
        assert manager.get(snapshot.job_id).status == "succeeded"

        db_path = default_data_catalog_paths(live_tree)["db_path"]
        assert db_path.exists()
        with DataCatalogStore(db_path).session() as conn:
            count = conn.execute("SELECT COUNT(*) FROM data_artifacts").fetchone()[0]
        assert count == 6

    def test_a_second_scan_is_refused_while_one_runs(self, live_tree):
        """One Rescan button, one scan. Two would race into the same rows."""
        manager = CatalogScanJobManager(max_concurrent_jobs=1, timeout_seconds=30.0)
        request = CatalogScanRequest(live_root=str(live_tree))
        first = manager.start_scan(request)
        if not manager.get(first.job_id).done:
            with pytest.raises(RuntimeError, match="limit reached"):
                manager.start_scan(request)
        assert _wait_for(lambda: manager.get(first.job_id).done)

    def test_an_empty_live_root_is_rejected(self):
        manager = CatalogScanJobManager()
        with pytest.raises(ValueError, match="live_root is required"):
            manager.start_scan(CatalogScanRequest(live_root="  "))

    def test_the_process_manager_carries_a_timeout(self):
        """The UI cannot be left polling a scan that never ends."""
        manager = get_catalog_scan_job_manager()
        assert manager.timeout_seconds is not None
        assert manager.timeout_seconds > 0
        assert manager.max_concurrent_jobs == 1

    def test_the_snapshot_survives_a_round_trip_through_dcc_store(self, live_tree):
        """dcc.Store holds JSON, and a snapshot carries a dataclass request."""
        import json

        manager = CatalogScanJobManager(max_concurrent_jobs=1, timeout_seconds=30.0)
        snapshot = manager.start_scan(CatalogScanRequest(live_root=str(live_tree)))
        assert _wait_for(lambda: manager.get(snapshot.job_id).done)
        state = snapshot_to_store(manager.get(snapshot.job_id))

        assert json.loads(json.dumps(state)) == state
        assert state["job_id"] == snapshot.job_id
        assert state["done"] is True
        assert state["files_indexed"] == 6
        assert snapshot_to_store(None) == {}


class _RecordingReporter:
    """The duck-typed reporter scan_data_folder expects, without a thread."""

    def __init__(self, cancel_after: int | None = None):
        self.updates: list[tuple[int | None, int | None, str | None]] = []
        self.checks = 0
        self.cancel_after = cancel_after

    def set_progress(self, current=None, total=None, message=None) -> None:
        self.updates.append((current, total, message))

    def raise_if_cancelled(self) -> None:
        self.checks += 1
        if self.cancel_after is not None and self.checks > self.cancel_after:
            raise CatalogScanCancelled("cancelled by the test")


class TestTheScanReportsProgressAndStops:
    def test_the_scan_reports_a_total_and_reaches_it(self, live_tree):
        """A progress signal the UI can render: current out of a real total."""
        store = DataCatalogStore(default_data_catalog_paths(live_tree)["db_path"])
        reporter = _RecordingReporter()

        result = scan_data_folder(live_tree, store=store, reporter=reporter)

        assert result["files_indexed"] == 6
        # The total is every file WALKED, not every file indexed: the catalog's
        # own sqlite database sits under Live/data and is walked and then
        # skipped. A bar that only counted indexable files would stall short of
        # 100% on any tree containing one.
        totals = {total for _, total, _ in reporter.updates if total is not None}
        assert totals == {result["files_seen"]}, (totals, result["files_seen"])
        assert reporter.updates[0][0] == 0
        assert reporter.updates[-1][0] == result["files_seen"]
        assert any(message for _, _, message in reporter.updates)

    def test_the_scan_stops_at_a_cancel(self, live_tree):
        """Cancellation is cooperative: the per-file checkpoint is the only
        place a scan can be stopped, because a thread cannot be killed."""
        store = DataCatalogStore(default_data_catalog_paths(live_tree)["db_path"])
        reporter = _RecordingReporter(cancel_after=2)

        with pytest.raises(CatalogScanCancelled):
            scan_data_folder(live_tree, store=store, reporter=reporter)

        with store.session() as conn:
            indexed = conn.execute("SELECT COUNT(*) FROM data_artifacts").fetchone()[0]
        assert indexed < 6, "the scan ran to completion despite being cancelled"

    def test_the_scan_still_works_with_no_reporter(self, live_tree):
        """main() and the self-tests pass none; the reporter is optional."""
        store = DataCatalogStore(default_data_catalog_paths(live_tree)["db_path"])
        result = scan_data_folder(live_tree, store=store)
        assert result["files_indexed"] == 6
