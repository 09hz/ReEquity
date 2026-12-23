"""Run the Data Catalog scan as a background job instead of in a callback.

bd ReEquity-5ut.7. ``scan_data_folder`` was called from
``data_library_queries.refresh_or_scan_catalog``, which the Data Library's
Rescan button invoked directly -- so the whole walk of ``Live/data`` ran
synchronously on a Dash callback thread, with no progress, no cancel and no
timeout. ``Live/data`` accumulates replay caches, Auto Lab run bundles and
market bars, so that was a UI hang waiting to grow into one.

This follows the SAME mechanism as the replay range jobs
(``services/replay/range_job_manager.py``), whose generic half now lives in
``services/jobs/background_job_manager.py``. It is not a second job system.
"""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
import threading

from services.jobs.background_job_manager import (
    BackgroundJobManager,
    JobCancelled,
    JobReporter,
    JobSnapshot,
)

from .scanner import scan_data_folder


# A scan reads every changed file in Live/data, so minutes are legitimate on a
# first run over a large tree; ten of them are not. The timeout exists so a
# scan that wedges -- a network mount that stops answering, a file that never
# finishes reading -- cannot leave the Data Library polling a job that will
# never end.
CATALOG_SCAN_TIMEOUT_SECONDS = 600.0


class CatalogScanCancelled(JobCancelled):
    """Raised inside the scan worker when the user cancels a scan."""


@dataclass(frozen=True)
class CatalogScanRequest:
    """Which tree to scan. Empty data_root means ``<live_root>/data``."""

    live_root: str
    data_root: str = ""


class CatalogScanJobManager(BackgroundJobManager):
    job_label = "Catalog scan job"
    thread_name_prefix = "catalog-scan-job"
    cancelled_exception = CatalogScanCancelled

    def _prepare_request(self, request: CatalogScanRequest) -> CatalogScanRequest:
        live_root = str(request.live_root or "").strip()
        if not live_root:
            raise ValueError("live_root is required")
        return CatalogScanRequest(
            live_root=live_root,
            data_root=str(request.data_root or "").strip(),
        )

    def start_scan(self, request: CatalogScanRequest) -> JobSnapshot:
        """Start a scan and return immediately with a queued snapshot."""

        def _worker(req: CatalogScanRequest, reporter: JobReporter) -> dict:
            # Imported here, not at module import time: data_library_queries
            # imports scanner, and the Data Library callbacks import this
            # module, so a top-level import would make the cycle visible as an
            # ImportError at app boot.
            from .data_library_queries import ensure_catalog, find_live_root

            live_root = find_live_root(Path(req.live_root))
            store = ensure_catalog(live_root)
            reporter.raise_if_cancelled()
            return scan_data_folder(
                live_root,
                data_root=Path(req.data_root) if req.data_root else None,
                store=store,
                reporter=reporter,
            )

        return self.start(request, _worker)


_default_manager: CatalogScanJobManager | None = None
_default_manager_lock = threading.RLock()


def get_catalog_scan_job_manager() -> CatalogScanJobManager:
    """The one scan job manager for this process.

    max_concurrent_jobs=1: two scans of the same tree would race each other
    into the same SQLite rows for no benefit, and the UI has one Rescan button.
    """
    global _default_manager
    with _default_manager_lock:
        if _default_manager is None:
            _default_manager = CatalogScanJobManager(
                max_concurrent_jobs=1,
                timeout_seconds=CATALOG_SCAN_TIMEOUT_SECONDS,
            )
        return _default_manager


def snapshot_to_store(snapshot: JobSnapshot | None) -> dict:
    """Flatten a snapshot into something dcc.Store can hold.

    A dcc.Store value must be JSON-serializable, and the snapshot carries a
    dataclass request, so hand the browser only the fields the polling
    callback needs back.
    """
    if snapshot is None:
        return {}
    return {
        "job_id": snapshot.job_id,
        "status": snapshot.status,
        "percent": float(snapshot.percent or 0.0),
        "message": snapshot.message or "",
        "error": snapshot.error or "",
        "files_indexed": int(snapshot.result_summary.get("files_indexed") or 0),
        "files_unchanged": int(snapshot.result_summary.get("files_unchanged") or 0),
        "files_seen": int(snapshot.result_summary.get("files_seen") or 0),
        "done": bool(snapshot.done),
    }
