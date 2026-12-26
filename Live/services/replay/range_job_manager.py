"""Background replay range loads.

The generic machinery that used to live here -- the job record, the progress
reporter, the worker thread, the snapshot, cancellation -- moved to
``services/jobs/background_job_manager.py`` under bd ReEquity-5ut.7, so the
Data Catalog scan could use the same mechanism instead of a second copy of it
(AGENTS.md rule 6). What stays here is only what is specific to a replay range
load: the request shape, its validation, and the ReplayService adapter.

The public API is unchanged: ``get_replay_range_job_manager()``, ``start``,
``start_for_replay_service``, ``get``, ``active_jobs``, ``list_jobs``,
``cancel``, ``cleanup_finished``, and snapshots carrying ``.request``.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Callable
import threading

from services.jobs.background_job_manager import (
    BackgroundJobManager,
    JobCancelled,
    JobReporter,
    JobSnapshot,
    JobStatus,
)


__all__ = [
    "JobStatus",
    "ReplayRangeJobRequest",
    "ReplayRangeJobSnapshot",
    "ReplayRangeJobCancelled",
    "ReplayRangeJobReporter",
    "ReplayRangeJobManager",
    "LoaderCallable",
    "get_replay_range_job_manager",
]


@dataclass(frozen=True)
class ReplayRangeJobRequest:
    """
    Immutable replay range job request.

    The job manager is intentionally UI-framework agnostic. The actual data
    loader is injected as a callable so this module can be tested without Dash,
    IBKR, or a live ReplayService.
    """

    symbol: str
    timeframe: str
    start_date: str
    end_date: str
    speed: float = 1.0
    force_refresh: bool = False
    metadata: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class ReplayRangeJobSnapshot(JobSnapshot):
    """A JobSnapshot whose ``request`` is a ReplayRangeJobRequest.

    No fields are added or re-declared. Re-declaring ``request`` to narrow its
    type would have to give it a default, which puts a defaulted field ahead of
    the base's non-default ``created_at`` and makes the dataclass unbuildable.
    """


class ReplayRangeJobCancelled(JobCancelled):
    """Raised inside a loader when cancellation has been requested."""


class ReplayRangeJobReporter(JobReporter):
    """Progress/cancel helper passed into the loader callable."""


LoaderCallable = Callable[[ReplayRangeJobRequest, ReplayRangeJobReporter], Any]


class ReplayRangeJobManager(BackgroundJobManager):
    """
    Background job manager for replay range loads.

    No timeout is set: an IBKR range load over many trading days legitimately
    runs for minutes and the user can already cancel it. The Data Catalog scan
    does set one, which is why the timeout lives on the base class rather than
    here.
    """

    job_label = "Replay range job"
    thread_name_prefix = "replay-range-job"
    snapshot_class = ReplayRangeJobSnapshot
    cancelled_exception = ReplayRangeJobCancelled

    def _prepare_request(self, request: ReplayRangeJobRequest) -> ReplayRangeJobRequest:
        clean_request = ReplayRangeJobRequest(
            symbol=str(request.symbol or "").upper().strip(),
            timeframe=str(request.timeframe or "1 min").strip() or "1 min",
            start_date=str(request.start_date or "").strip(),
            end_date=str(request.end_date or request.start_date or "").strip(),
            speed=float(request.speed or 1.0),
            force_refresh=bool(request.force_refresh),
            metadata=dict(request.metadata or {}),
        )

        if not clean_request.symbol:
            raise ValueError("symbol is required")
        if not clean_request.start_date:
            raise ValueError("start_date is required")
        if not clean_request.end_date:
            raise ValueError("end_date is required")

        return clean_request

    def start_for_replay_service(
        self,
        *,
        replay_service: Any,
        symbol: str,
        timeframe: str,
        start_date: str,
        end_date: str,
        speed: float = 1.0,
        force_refresh: bool = False,
        metadata: dict[str, Any] | None = None,
    ) -> ReplayRangeJobSnapshot:
        """
        Convenience wrapper around replay_service.load_date_range(...).

        Cancellation cannot interrupt a blocking IBKR request; it takes effect
        when the day in flight returns, before the next day is requested.
        """

        request = ReplayRangeJobRequest(
            symbol=symbol,
            timeframe=timeframe,
            start_date=start_date,
            end_date=end_date,
            speed=speed,
            force_refresh=force_refresh,
            metadata=metadata or {},
        )

        def _loader(req: ReplayRangeJobRequest, reporter: ReplayRangeJobReporter) -> dict[str, Any]:
            def _report_day(index: int, total: int, message: str) -> None:
                # load_date_range calls this after every trading day, outside
                # its per-day error handling, so raising here stops the range
                # after the day in flight instead of after the whole range
                # (bd ReEquity-7zv).
                reporter.raise_if_cancelled()
                reporter.set_progress(index, total, message)

            reporter.raise_if_cancelled()
            days = replay_service.trading_days(req.start_date, req.end_date)
            first_day = f": {days[0]} ({len(days)} trading day(s))" if days else ""
            reporter.set_progress(
                0, len(days), f"Loading {req.symbol} {req.timeframe} replay range{first_day}"
            )
            result = replay_service.load_date_range(
                symbol=req.symbol,
                start_date=req.start_date,
                end_date=req.end_date,
                timeframe=req.timeframe,
                speed=req.speed,
                force_refresh=req.force_refresh,
                progress=_report_day,
            )
            reporter.raise_if_cancelled()
            rows = 0
            first = None
            last = None
            try:
                rows = int(len(result)) if result is not None else 0
                if rows and "time" in result.columns:
                    first = str(result["time"].iloc[0])
                    last = str(result["time"].iloc[-1])
            except Exception:
                rows = 0
            reporter.set_progress(message=f"Loaded {rows:,} replay bars.")
            return {
                "rows": rows,
                "first": first,
                "last": last,
                "symbol": req.symbol,
                "timeframe": req.timeframe,
                "start_date": req.start_date,
                "end_date": req.end_date,
            }

        return self.start(request, _loader)


# Module-level manager for the replay callbacks in Live/callbacks.py.
_default_manager: ReplayRangeJobManager | None = None
_default_manager_lock = threading.RLock()


def get_replay_range_job_manager() -> ReplayRangeJobManager:
    global _default_manager
    with _default_manager_lock:
        if _default_manager is None:
            _default_manager = ReplayRangeJobManager(max_concurrent_jobs=1)
        return _default_manager
