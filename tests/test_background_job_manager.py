"""The one in-process background job mechanism.

Extracted from services/replay/range_job_manager.py under bd ReEquity-5ut.7 so
the Data Catalog scan could use it instead of a second copy (AGENTS.md rule 6).
These tests cover the parts the replay manager never had a test for and the
timeout the scan needs: a worker that reports progress, one that is cancelled,
one that raises, and one that ignores the reporter entirely and must still stop
being reported as running.
"""
from __future__ import annotations

import threading
import time

import pytest

from services.jobs.background_job_manager import (
    BackgroundJobManager,
    JobCancelled,
    JobTimedOut,
)


def _wait_for(predicate, timeout: float = 5.0) -> bool:
    """Poll until predicate() or timeout. Returns whether it became true.

    A bare sleep would either be flaky on a loaded machine or slow on an idle
    one.
    """
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return True
        time.sleep(0.01)
    return False


class TestProgressAndCompletion:
    def test_start_returns_before_the_worker_finishes(self):
        manager = BackgroundJobManager()
        release = threading.Event()

        def worker(request, reporter):
            release.wait(5.0)
            return {"ok": True}

        snapshot = manager.start({"n": 1}, worker)
        assert snapshot.status in {"queued", "running"}, snapshot.status
        assert not snapshot.done

        release.set()
        assert _wait_for(lambda: manager.get(snapshot.job_id).done)
        final = manager.get(snapshot.job_id)
        assert final.status == "succeeded", final.error
        assert final.percent == 100.0
        assert final.result_summary == {"ok": True}

    def test_progress_is_visible_while_the_worker_runs(self):
        manager = BackgroundJobManager()
        reported = threading.Event()
        release = threading.Event()

        def worker(request, reporter):
            reporter.set_progress(3, 10, "three of ten")
            reported.set()
            release.wait(5.0)
            return None

        snapshot = manager.start(None, worker)
        assert _wait_for(reported.is_set)
        mid = manager.get(snapshot.job_id)
        assert (mid.progress_current, mid.progress_total) == (3, 10), mid
        assert mid.percent == 30.0, mid.percent
        assert mid.message == "three of ten"
        release.set()
        assert _wait_for(lambda: manager.get(snapshot.job_id).done)

    def test_a_raising_worker_is_reported_as_failed(self):
        manager = BackgroundJobManager()

        def worker(request, reporter):
            raise KeyError("no such thing")

        snapshot = manager.start(None, worker)
        assert _wait_for(lambda: manager.get(snapshot.job_id).done)
        final = manager.get(snapshot.job_id)
        assert final.status == "failed"
        assert "KeyError" in (final.error or "")
        assert "traceback" in final.result_summary


class TestCancellation:
    def test_a_cooperative_worker_stops_when_cancelled(self):
        manager = BackgroundJobManager()
        running = threading.Event()

        def worker(request, reporter):
            running.set()
            for _ in range(500):
                reporter.raise_if_cancelled()
                time.sleep(0.01)
            return "never"

        snapshot = manager.start(None, worker)
        assert _wait_for(running.is_set)
        manager.cancel(snapshot.job_id)
        assert _wait_for(lambda: manager.get(snapshot.job_id).done)
        assert manager.get(snapshot.job_id).status == "cancelled"

    def test_cancelling_a_finished_job_is_a_no_op(self):
        manager = BackgroundJobManager()
        snapshot = manager.start(None, lambda request, reporter: {"rows": 1})
        assert _wait_for(lambda: manager.get(snapshot.job_id).done)
        after = manager.cancel(snapshot.job_id)
        assert after.status == "succeeded"


class TestTimeout:
    def test_a_cooperative_worker_times_out_at_its_checkpoint(self):
        manager = BackgroundJobManager(timeout_seconds=0.05)
        raised: list[str] = []

        def worker(request, reporter):
            for _ in range(500):
                try:
                    reporter.raise_if_cancelled()
                except JobTimedOut as exc:
                    raised.append(str(exc))
                    raise
                time.sleep(0.01)
            return "never"

        snapshot = manager.start(None, worker)
        # Waited on the worker's own observation, not on manager.get(): polling
        # get() runs the stalled-job sweep, which would reach the same verdict
        # by the other route and hide whether the checkpoint works at all.
        assert _wait_for(lambda: bool(raised)), "the worker never saw JobTimedOut"
        assert "timeout" in raised[0]
        assert _wait_for(lambda: manager.get(snapshot.job_id).done)
        final = manager.get(snapshot.job_id)
        assert final.status == "timed_out", final.status
        assert "timeout" in (final.error or "")

    def test_a_worker_that_ignores_the_reporter_is_still_reported_as_timed_out(self):
        """The hang this timeout exists to prevent.

        A worker blocked in one long call never reaches a checkpoint, so the
        thread cannot be stopped. The UI must still be told, or it polls a
        "running" job forever.
        """
        manager = BackgroundJobManager(timeout_seconds=0.05)
        release = threading.Event()

        def worker(request, reporter):
            release.wait(5.0)
            return "late"

        snapshot = manager.start(None, worker)
        try:
            assert _wait_for(lambda: manager.get(snapshot.job_id).status == "timed_out")
            final = manager.get(snapshot.job_id)
            assert final.done
            assert "abandoned" in (final.error or "")
            # The slot must be released, or no further scan could ever start.
            assert manager.active_jobs() == []
        finally:
            release.set()

    def test_no_timeout_means_no_timeout(self):
        """The replay manager relies on this: a long IBKR load is legitimate."""
        manager = BackgroundJobManager()
        release = threading.Event()

        def worker(request, reporter):
            release.wait(5.0)
            return "fine"

        snapshot = manager.start(None, worker)
        try:
            time.sleep(0.15)
            assert manager.get(snapshot.job_id).status == "running"
        finally:
            release.set()
        assert _wait_for(lambda: manager.get(snapshot.job_id).done)
        assert manager.get(snapshot.job_id).status == "succeeded"


class TestJobSlots:
    def test_the_concurrency_limit_is_enforced(self):
        manager = BackgroundJobManager(max_concurrent_jobs=1)
        release = threading.Event()

        def worker(request, reporter):
            release.wait(5.0)
            return None

        first = manager.start(None, worker)
        try:
            with pytest.raises(RuntimeError, match="limit reached"):
                manager.start(None, worker)
        finally:
            release.set()
        assert _wait_for(lambda: manager.get(first.job_id).done)

    def test_a_validating_subclass_rejects_before_a_job_exists(self):
        class Picky(BackgroundJobManager):
            def _prepare_request(self, request):
                if not request:
                    raise ValueError("request is required")
                return request

        manager = Picky()
        with pytest.raises(ValueError, match="request is required"):
            manager.start(None, lambda request, reporter: None)
        assert manager.list_jobs() == []

    def test_cleanup_removes_only_finished_jobs(self):
        manager = BackgroundJobManager(max_concurrent_jobs=2)
        done = manager.start(None, lambda request, reporter: None)
        assert _wait_for(lambda: manager.get(done.job_id).done)
        release = threading.Event()
        live = manager.start(None, lambda request, reporter: release.wait(5.0))
        try:
            assert manager.cleanup_finished(max_age_seconds=0) == 1
            assert [job.job_id for job in manager.list_jobs()] == [live.job_id]
        finally:
            release.set()
        assert _wait_for(lambda: manager.get(live.job_id).done)


class TestExceptionHierarchy:
    def test_a_timeout_is_not_a_cancellation(self):
        """Reported separately on purpose: the user did not ask for a timeout."""
        assert not issubclass(JobTimedOut, JobCancelled)
        assert not issubclass(JobCancelled, JobTimedOut)
