"""In-process background jobs with cooperative progress, cancel and timeout.

This is the ONE job mechanism for work that must not run on a Dash callback
thread. It was extracted verbatim from
``services/replay/range_job_manager.py``, which already had all of it except
the timeout; ``ReplayRangeJobManager`` is now a thin subclass of this, so
there is one implementation rather than two (AGENTS.md rule 6).

The shape a caller follows:

    manager = SomeJobManager()
    snapshot = manager.start(request, worker)   # returns immediately
    ...
    snapshot = manager.get(snapshot.job_id)     # polled from a dcc.Interval

``worker(request, reporter)`` runs on a daemon thread. It reports progress
through the reporter and must call ``reporter.raise_if_cancelled()``
periodically -- cancellation and the timeout are both COOPERATIVE, because a
Python thread cannot be killed from outside.

Deliberately conservative, as the replay manager was:
  * one manager instance owns its jobs
  * no multiprocessing
  * no external queue or database
  * no Dash imports -- so this is testable without a browser

The Auto Lab runner (``services/ai/auto_lab_orchestrator/
auto_lab_main_callbacks.py:37``) is a separate manager on purpose: it supervises
a SUBPROCESS, parses its stdout for progress and can terminate it, none of
which applies to in-process work. It is not a second copy of this.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Callable, Literal
import threading
import traceback
import uuid


JobStatus = Literal["queued", "running", "succeeded", "failed", "cancelled", "timed_out"]

TERMINAL_STATUSES = {"succeeded", "failed", "cancelled", "timed_out"}
ACTIVE_STATUSES = {"queued", "running"}


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


def _iso(dt: datetime | None) -> str | None:
    if dt is None:
        return None
    try:
        return dt.isoformat()
    except Exception:
        return str(dt)


class JobCancelled(RuntimeError):
    """Raised inside a worker when cancellation has been requested."""


class JobTimedOut(RuntimeError):
    """Raised inside a worker when the job outlived its timeout.

    Deliberately NOT a subclass of JobCancelled: a timeout is a failure the
    user did not ask for, and the UI should say so rather than reporting it as
    "cancelled".
    """


@dataclass(frozen=True)
class JobSnapshot:
    """Serializable snapshot suitable for dcc.Store, logs, or tests."""

    job_id: str
    status: JobStatus
    request: Any
    created_at: str | None
    started_at: str | None
    finished_at: str | None
    progress_current: int
    progress_total: int
    percent: float
    message: str
    error: str | None = None
    result_summary: dict[str, Any] = field(default_factory=dict)
    # Cancel was pressed but the worker has not reached a checkpoint yet; the
    # status stays "running" until it does.
    cancel_requested: bool = False

    @property
    def done(self) -> bool:
        return self.status in TERMINAL_STATUSES


class JobReporter:
    """Progress/cancel helper passed into the worker callable."""

    def __init__(self, job: "_Job") -> None:
        self._job = job

    @property
    def job_id(self) -> str:
        return self._job.job_id

    def is_cancelled(self) -> bool:
        return self._job.cancel_event.is_set()

    def is_timed_out(self) -> bool:
        return self._job.timed_out()

    def raise_if_cancelled(self) -> None:
        """Stop the worker if it has been cancelled or has run out of time.

        Workers call this; the manager cannot interrupt a thread. A worker that
        never calls it still gets reported as timed out to the UI (see
        _mark_stalled_active_jobs_locked), but it keeps running in the
        background until it finishes on its own.
        """
        if self._job.timed_out():
            raise JobTimedOut(
                f"{self._job.job_label} {self.job_id} exceeded its "
                f"{self._job.timeout_seconds:g}s timeout."
            )
        if self.is_cancelled():
            raise self._job.cancelled_exception(
                f"{self._job.job_label} {self.job_id} cancelled."
            )

    def set_progress(
        self,
        current: int | None = None,
        total: int | None = None,
        message: str | None = None,
    ) -> None:
        self._job.set_progress(current=current, total=total, message=message)


WorkerCallable = Callable[[Any, JobReporter], Any]


class _Job:
    def __init__(
        self,
        *,
        job_id: str,
        request: Any,
        worker: WorkerCallable,
        job_label: str = "Job",
        cancelled_exception: type[BaseException] = JobCancelled,
        timeout_seconds: float | None = None,
    ) -> None:
        self.job_id = job_id
        self.request = request
        self.worker = worker
        self.job_label = job_label
        self.cancelled_exception = cancelled_exception
        self.timeout_seconds = (
            None if timeout_seconds is None else max(0.0, float(timeout_seconds))
        )
        self.status: JobStatus = "queued"
        self.created_at = _utc_now()
        self.started_at: datetime | None = None
        self.finished_at: datetime | None = None
        self.progress_current = 0
        self.progress_total = 1
        self.message = "Queued"
        self.error: str | None = None
        self.result_summary: dict[str, Any] = {}
        self.cancel_event = threading.Event()
        self.lock = threading.RLock()
        self.thread: threading.Thread | None = None

    def elapsed_seconds(self) -> float:
        with self.lock:
            start = self.started_at or self.created_at
            end = self.finished_at or _utc_now()
        return max(0.0, (end - start).total_seconds())

    def timed_out(self) -> bool:
        if self.timeout_seconds is None:
            return False
        with self.lock:
            if self.status in TERMINAL_STATUSES:
                return False
        return self.elapsed_seconds() > self.timeout_seconds

    def set_progress(
        self,
        current: int | None = None,
        total: int | None = None,
        message: str | None = None,
    ) -> None:
        with self.lock:
            if total is not None:
                self.progress_total = max(1, int(total))
            if current is not None:
                self.progress_current = max(0, int(current))
            if self.progress_current > self.progress_total:
                self.progress_total = self.progress_current
            # Once cancel is requested, the worker's progress must not paint
            # over "Cancellation requested" and make the job look unaffected.
            if message and not self.cancel_event.is_set():
                self.message = str(message)

    def snapshot(self, snapshot_class: type[JobSnapshot] = JobSnapshot) -> JobSnapshot:
        with self.lock:
            total = max(1, int(self.progress_total or 1))
            current = max(0, min(int(self.progress_current or 0), total))
            percent = round((current / total) * 100.0, 2)
            if self.status == "succeeded":
                percent = 100.0
            return snapshot_class(
                job_id=self.job_id,
                status=self.status,
                request=self.request,
                created_at=_iso(self.created_at),
                started_at=_iso(self.started_at),
                finished_at=_iso(self.finished_at),
                progress_current=current,
                progress_total=total,
                percent=percent,
                message=self.message,
                error=self.error,
                result_summary=dict(self.result_summary or {}),
                cancel_requested=self.cancel_event.is_set() and self.status not in TERMINAL_STATUSES,
            )


class BackgroundJobManager:
    """Small in-process background job manager.

    Subclasses customise the four class attributes below and, if their request
    needs validating, override ``_prepare_request``.
    """

    job_label: str = "Job"
    thread_name_prefix: str = "background-job"
    snapshot_class: type[JobSnapshot] = JobSnapshot
    cancelled_exception: type[BaseException] = JobCancelled

    def __init__(
        self,
        *,
        max_concurrent_jobs: int = 1,
        timeout_seconds: float | None = None,
    ) -> None:
        self.max_concurrent_jobs = max(1, int(max_concurrent_jobs or 1))
        self.timeout_seconds = (
            None if timeout_seconds is None else max(0.0, float(timeout_seconds))
        )
        self._jobs: dict[str, _Job] = {}
        self._lock = threading.RLock()

    # -- hooks ---------------------------------------------------------

    def _prepare_request(self, request: Any) -> Any:
        """Validate/normalize a request before the job is created.

        Raise ValueError or TypeError here and ``start`` propagates it without
        having created a job. The default accepts anything.
        """
        return request

    # -- internals -----------------------------------------------------

    def _mark_dead_active_jobs_locked(self) -> None:
        """Release job slots if a worker thread died before updating status."""
        for job in self._jobs.values():
            if job.status not in ACTIVE_STATUSES:
                continue

            thread = job.thread
            if thread is None or thread.is_alive():
                continue

            with job.lock:
                if job.status not in ACTIVE_STATUSES:
                    continue
                job.status = "failed"
                job.finished_at = _utc_now()
                job.message = "Worker stopped"
                job.error = f"{job.job_label} worker stopped before completing."

    def _mark_stalled_active_jobs_locked(self) -> None:
        """Report jobs that outlived the timeout without noticing.

        A cooperative worker raises JobTimedOut from raise_if_cancelled() and
        ends itself. One that blocks in a single long call never gets there,
        and without this the UI would poll a "running" job forever -- which is
        the hang this timeout exists to prevent.

        The thread cannot be killed, so it keeps running (it is a daemon, so it
        does not hold the process open). The cancel event is set so that it
        stops at its next checkpoint, and the job slot is released.
        """
        for job in self._jobs.values():
            if job.status not in ACTIVE_STATUSES or not job.timed_out():
                continue
            with job.lock:
                if job.status not in ACTIVE_STATUSES:
                    continue
                job.cancel_event.set()
                job.status = "timed_out"
                job.finished_at = _utc_now()
                job.message = "Timed out"
                job.error = (
                    f"{job.job_label} {job.job_id} exceeded its "
                    f"{job.timeout_seconds:g}s timeout and was abandoned."
                )

    def _sweep_locked(self) -> None:
        self._mark_dead_active_jobs_locked()
        self._mark_stalled_active_jobs_locked()

    # -- public API ----------------------------------------------------

    def active_jobs(self) -> list[JobSnapshot]:
        with self._lock:
            self._sweep_locked()
            return [
                job.snapshot(self.snapshot_class)
                for job in self._jobs.values()
                if job.status in ACTIVE_STATUSES
            ]

    def start(
        self,
        request: Any,
        worker: WorkerCallable,
        *,
        job_id: str | None = None,
    ) -> JobSnapshot:
        if not callable(worker):
            raise TypeError("worker must be callable")

        clean_request = self._prepare_request(request)

        with self._lock:
            self._sweep_locked()
            running = [
                job for job in self._jobs.values() if job.status in ACTIVE_STATUSES
            ]
            if len(running) >= self.max_concurrent_jobs:
                raise RuntimeError(
                    f"{self.job_label} limit reached: "
                    f"{len(running)}/{self.max_concurrent_jobs}"
                )

            safe_job_id = job_id or uuid.uuid4().hex[:16]
            if safe_job_id in self._jobs:
                raise ValueError(f"{self.job_label} already exists: {safe_job_id}")

            job = _Job(
                job_id=safe_job_id,
                request=clean_request,
                worker=worker,
                job_label=self.job_label,
                cancelled_exception=self.cancelled_exception,
                timeout_seconds=self.timeout_seconds,
            )
            self._jobs[safe_job_id] = job

            thread = threading.Thread(
                target=self._run_job,
                args=(safe_job_id,),
                name=f"{self.thread_name_prefix}-{safe_job_id}",
                daemon=True,
            )
            job.thread = thread
            thread.start()

            return job.snapshot(self.snapshot_class)

    def _run_job(self, job_id: str) -> None:
        job = self._jobs[job_id]
        reporter = JobReporter(job)

        with job.lock:
            job.status = "running"
            job.started_at = _utc_now()
            job.message = "Running"

        try:
            reporter.raise_if_cancelled()
            result = job.worker(job.request, reporter)
            reporter.raise_if_cancelled()

            with job.lock:
                if job.status in TERMINAL_STATUSES:
                    # Reported as timed out or cancelled while it was still
                    # working. Honour that rather than claiming success for a
                    # job the UI already closed out.
                    return
                job.status = "succeeded"
                job.finished_at = _utc_now()
                job.message = job.message or "Complete"
                job.progress_current = max(job.progress_current, job.progress_total)
                job.result_summary = self._summarize_result(result)

        except JobTimedOut as exc:
            with job.lock:
                if job.status in TERMINAL_STATUSES:
                    return
                job.status = "timed_out"
                job.finished_at = _utc_now()
                job.message = "Timed out"
                job.error = str(exc)

        except self.cancelled_exception as exc:
            with job.lock:
                # A job the sweep already reported as timed_out must not be
                # downgraded to "cancelled" when its worker finally notices:
                # _mark_stalled_active_jobs_locked sets the cancel event, so
                # the worker's next checkpoint raises the CANCELLED exception
                # even though the reason was the timeout.
                if job.status in TERMINAL_STATUSES:
                    return
                job.status = "cancelled"
                job.finished_at = _utc_now()
                job.message = "Cancelled"
                job.error = str(exc)

        except Exception as exc:
            with job.lock:
                if job.status in TERMINAL_STATUSES:
                    return
                job.status = "failed"
                job.finished_at = _utc_now()
                job.message = "Failed"
                job.error = f"{type(exc).__name__}: {exc}"
                job.result_summary = {
                    "traceback": traceback.format_exc(limit=12),
                }

    def _summarize_result(self, result: Any) -> dict[str, Any]:
        if result is None:
            return {"rows": 0}

        if isinstance(result, dict):
            return dict(result)

        summary: dict[str, Any] = {
            "type": type(result).__name__,
        }

        try:
            summary["rows"] = int(len(result))
        except Exception:
            pass

        try:
            if "time" in result.columns and len(result) > 0:
                summary["first"] = str(result["time"].iloc[0])
                summary["last"] = str(result["time"].iloc[-1])
        except Exception:
            pass

        return summary

    def get(self, job_id: str) -> JobSnapshot | None:
        with self._lock:
            self._sweep_locked()
            job = self._jobs.get(str(job_id or ""))
            return job.snapshot(self.snapshot_class) if job else None

    def job_to_follow(self, job_id: str | None) -> JobSnapshot | None:
        """The job a UI holding ``job_id`` should be showing, or None.

        A browser tab can lose its handle -- it was closed or reloaded while
        the worker thread kept running -- or hold a handle to a job that ended
        while nobody was watching. The job it held wins if the manager still
        knows it, so a finished result is still collected. Otherwise the tab
        adopts whatever is active, so a running job is never left orphaned
        with its slot held and nobody able to see or cancel it.
        """
        held = self.get(job_id) if str(job_id or "").strip() else None
        if held is not None:
            return held
        active = self.active_jobs()
        return active[0] if active else None

    def list_jobs(self) -> list[JobSnapshot]:
        with self._lock:
            self._sweep_locked()
            return [job.snapshot(self.snapshot_class) for job in self._jobs.values()]

    def cancel(self, job_id: str) -> JobSnapshot | None:
        with self._lock:
            self._sweep_locked()
            job = self._jobs.get(str(job_id or ""))
            if job is None:
                return None

            with job.lock:
                if job.status in TERMINAL_STATUSES:
                    return job.snapshot(self.snapshot_class)
                job.cancel_event.set()
                job.message = "Cancellation requested"
                if job.status == "queued":
                    job.status = "cancelled"
                    job.finished_at = _utc_now()
                return job.snapshot(self.snapshot_class)

    def cleanup_finished(self, *, max_age_seconds: int = 3600) -> int:
        cutoff_seconds = max(0, int(max_age_seconds or 0))
        now = _utc_now()
        removed = 0

        with self._lock:
            for job_id, job in list(self._jobs.items()):
                snap = job.snapshot(self.snapshot_class)
                if not snap.done:
                    continue
                finished = job.finished_at or job.created_at
                age = (now - finished).total_seconds()
                if age >= cutoff_seconds:
                    self._jobs.pop(job_id, None)
                    removed += 1

        return removed
