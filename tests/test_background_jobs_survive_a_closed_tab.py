"""A background job survives the browser tab that started it.

Closing or reloading the tab does not stop a replay range load or a catalog
scan: the worker is a daemon thread that keeps running and keeps its slot. The
tab used to hold the only handle, in a memory-backed dcc.Store, so an
accidental close orphaned the job -- nobody could see it, cancel it or collect
it, and its slot stayed held (bd ReEquity-guc).

What is protected here:
  * a tab with no handle reattaches to the job that is running;
  * a tab holding a handle to a job that ended still collects that ending;
  * the leave-site guard is armed while a job runs and disarmed on EVERY way a
    job ends -- succeeded, cancelled, failed, timed out -- because the failure
    path is where a naive guard stays armed forever.

The beforeunload listener in Live/assets/leave_guard.js is JavaScript and is
not executed here; only its wiring is checked.
"""
from __future__ import annotations

import threading
import time
from pathlib import Path

import pytest
from dash import no_update
from dash._callback_context import context_value
from dash._utils import AttributeDict

from services.experiments import callbacks as experiments_callbacks
from services.data_catalog.scan_job_manager import CatalogScanJobManager, CatalogScanRequest
from services.jobs import leave_guard
from services.jobs.background_job_manager import BackgroundJobManager
from services.replay import range_job_manager
from services.replay.range_job_manager import ReplayRangeJobManager, ReplayRangeJobRequest

LIVE_ROOT = Path(__file__).resolve().parents[1] / "Live"


def _wait_for(predicate, timeout: float = 5.0) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return True
        time.sleep(0.01)
    return False


@pytest.fixture
def release():
    """An event every blocking worker waits on; set at teardown so no thread leaks."""
    event = threading.Event()
    yield event
    event.set()


def _blocking(release):
    def worker(request, reporter):
        release.wait(10.0)
        return {}

    return worker


def _failing(request, reporter):
    raise RuntimeError("provider went away")


def _replay_request() -> ReplayRangeJobRequest:
    return ReplayRangeJobRequest(
        symbol="SPY", timeframe="1 min", start_date="2026-11-23", end_date="2026-11-24"
    )


def _ended(manager, snapshot, status):
    assert _wait_for(lambda: manager.get(snapshot.job_id).status == status), (
        manager.get(snapshot.job_id)
    )


# ---------------------------------------------------------------------------
# Reconciliation in the manager
# ---------------------------------------------------------------------------


class TestATabFindsItsJobAgain:
    def test_a_tab_without_a_handle_adopts_the_running_job(self, release):
        manager = BackgroundJobManager()
        running = manager.start({}, _blocking(release))

        followed = manager.job_to_follow(None)

        assert followed is not None and followed.job_id == running.job_id

    def test_a_handle_to_an_ended_job_is_still_collected(self):
        manager = BackgroundJobManager()
        failed = manager.start({}, _failing)
        _ended(manager, failed, "failed")

        followed = manager.job_to_follow(failed.job_id)

        assert followed.job_id == failed.job_id and followed.status == "failed"

    def test_a_stale_handle_with_nothing_running_follows_nothing(self):
        assert BackgroundJobManager().job_to_follow("gone-after-restart") is None

    def test_a_stale_handle_gives_way_to_the_running_job(self, release):
        manager = BackgroundJobManager()
        running = manager.start({}, _blocking(release))

        assert manager.job_to_follow("gone-after-restart").job_id == running.job_id

    def test_an_ended_job_is_not_adopted_by_a_tab_without_a_handle(self):
        manager = BackgroundJobManager()
        failed = manager.start({}, _failing)
        _ended(manager, failed, "failed")

        assert manager.job_to_follow(None) is None


# ---------------------------------------------------------------------------
# The leave-site guard's arm/disarm decision
# ---------------------------------------------------------------------------


class TestTheLeaveGuardIsArmedOnlyWhileAJobRuns:
    def test_nothing_running_does_not_arm(self):
        assert leaving_would_abandon([BackgroundJobManager()]) is False

    def test_a_running_job_arms(self, release):
        manager = BackgroundJobManager()
        manager.start({}, _blocking(release))
        assert leaving_would_abandon([BackgroundJobManager(), manager]) is True

    def test_success_disarms(self):
        manager = BackgroundJobManager()
        done = manager.start({}, lambda request, reporter: {})
        _ended(manager, done, "succeeded")
        assert leaving_would_abandon([manager]) is False

    def test_failure_disarms(self):
        manager = BackgroundJobManager()
        failed = manager.start({}, _failing)
        _ended(manager, failed, "failed")
        assert leaving_would_abandon([manager]) is False

    def test_a_timeout_disarms_even_while_the_worker_is_still_blocked(self, release):
        """The worker never reaches a checkpoint; the thread is still alive.

        The manager reports it timed out anyway, and that must be enough to
        disarm -- the user cannot do anything about a thread that ignores its
        timeout, so a dialog would only be a trap.
        """
        manager = BackgroundJobManager(timeout_seconds=0.05)
        stuck = manager.start({}, _blocking(release))
        assert _wait_for(lambda: manager.get(stuck.job_id).status == "timed_out")
        assert leaving_would_abandon([manager]) is False

    def test_cancellation_disarms(self, release):
        manager = BackgroundJobManager()

        def cooperative(request, reporter):
            while not release.wait(0.01):
                reporter.raise_if_cancelled()

        job = manager.start({}, cooperative)
        manager.cancel(job.job_id)
        _ended(manager, job, "cancelled")
        assert leaving_would_abandon([manager]) is False

    def test_a_manager_that_cannot_answer_does_not_trap_the_user(self):
        class Broken:
            def active_jobs(self):
                raise RuntimeError("lock poisoned")

        assert leaving_would_abandon([Broken()]) is False


def leaving_would_abandon(managers):
    return leave_guard.leaving_would_abandon_a_job(managers)


# ---------------------------------------------------------------------------
# The registered callbacks, called with a synthetic callback context
# ---------------------------------------------------------------------------


def _callback(app_module, output_fragment: str):
    matches = [
        spec["callback"]
        for key, spec in app_module.app.callback_map.items()
        if output_fragment in key
    ]
    assert len(matches) == 1, f"{output_fragment}: {len(matches)} callbacks"
    return matches[0].__wrapped__


@pytest.fixture
def triggered_by():
    tokens = []

    def _set(prop_id: str):
        tokens.append(
            context_value.set(AttributeDict(triggered_inputs=[{"prop_id": prop_id, "value": 1}]))
        )

    yield _set
    for token in reversed(tokens):
        context_value.reset(token)


@pytest.fixture
def replay_manager(monkeypatch):
    manager = ReplayRangeJobManager(max_concurrent_jobs=1)
    monkeypatch.setattr(range_job_manager, "get_replay_range_job_manager", lambda: manager)
    return manager


def _poll_replay(app_module, store):
    poll = _callback(app_module, "replay-range-cancel.disabled")
    status, overlay, _max, _value, _render, new_store, _progress, cancel_disabled = poll(
        1, None, store, "watch", 0
    )
    return status, overlay, new_store, cancel_disabled


class TestTheReplayPollReattaches:
    def test_a_reopened_tab_picks_up_the_running_range_load(
        self, app_module, replay_manager, triggered_by, release
    ):
        triggered_by("ui-interval.n_intervals")
        running = replay_manager.start(_replay_request(), _blocking(release))

        _status, overlay, store, cancel_disabled = _poll_replay(app_module, None)

        assert store["job_id"] == running.job_id
        assert overlay == "watch-loading-overlay"
        assert cancel_disabled is False, "the user must be able to cancel the adopted job"

    def test_an_idle_tab_stays_idle(self, app_module, replay_manager, triggered_by):
        triggered_by("ui-interval.n_intervals")

        _status, _overlay, store, cancel_disabled = _poll_replay(app_module, None)

        assert store is no_update and cancel_disabled is True

    def test_a_timed_out_load_releases_the_handle(
        self, app_module, replay_manager, triggered_by, release
    ):
        triggered_by("ui-interval.n_intervals")
        replay_manager.timeout_seconds = 0.05
        stuck = replay_manager.start(_replay_request(), _blocking(release))
        assert _wait_for(lambda: replay_manager.get(stuck.job_id).status == "timed_out")

        status, overlay, store, cancel_disabled = _poll_replay(
            app_module, {"job_id": stuck.job_id, "status": "running"}
        )

        assert store is None, "a timed-out job must not be polled forever"
        assert cancel_disabled is True
        assert overlay == "watch-loading-overlay hidden"
        assert "timed out" in status

    def test_a_failed_load_releases_the_handle(self, app_module, replay_manager, triggered_by):
        triggered_by("ui-interval.n_intervals")
        failed = replay_manager.start(_replay_request(), _failing)
        _ended(replay_manager, failed, "failed")

        status, _overlay, store, cancel_disabled = _poll_replay(
            app_module, {"job_id": failed.job_id, "status": "running"}
        )

        assert store is None and cancel_disabled is True
        assert "failed" in status


@pytest.fixture
def scan_manager(monkeypatch):
    manager = CatalogScanJobManager(max_concurrent_jobs=1)
    monkeypatch.setattr(experiments_callbacks, "get_catalog_scan_job_manager", lambda: manager)
    return manager


class TestTheScanPollReattaches:
    def test_a_reopened_tab_picks_up_the_running_scan(
        self, app_module, scan_manager, triggered_by, release
    ):
        triggered_by("data-library-scan-poll.n_intervals")
        running = scan_manager.start(CatalogScanRequest(live_root="unused"), _blocking(release))
        poll = _callback(app_module, "data-library-catalog-refresh-trigger.data")

        store, _children, poll_disabled, cancel_disabled, _refresh = poll(1, None, None, 0)

        assert store["job_id"] == running.job_id
        assert poll_disabled is False and cancel_disabled is False

    def test_with_nothing_running_the_first_tick_switches_the_poll_off(
        self, app_module, scan_manager, triggered_by
    ):
        triggered_by("data-library-scan-poll.n_intervals")
        poll = _callback(app_module, "data-library-catalog-refresh-trigger.data")

        store, _children, poll_disabled, cancel_disabled, _refresh = poll(1, None, None, 0)

        assert store is no_update
        assert poll_disabled is True and cancel_disabled is True


class TestTheLeaveGuardCallback:
    def test_it_arms_from_the_managers_not_from_the_browser_store(
        self, app_module, monkeypatch, release
    ):
        """A stale 'running' replay store must not keep the guard armed.

        The replay store is only refreshed on the Watch tab, so after a load
        ends while the user is elsewhere it still says running.
        """
        manager = BackgroundJobManager()
        monkeypatch.setattr(leave_guard, "guarded_job_managers", lambda: [manager])
        refresh = _callback(app_module, "leave-guard-armed.data")
        stale_store = {"job_id": "x", "status": "running"}

        assert refresh(1, stale_store, None, True) is False

        manager.start({}, _blocking(release))
        assert refresh(2, None, None, False) is True
        assert refresh(3, None, None, True) is no_update


# ---------------------------------------------------------------------------
# Wiring that the behaviour above depends on
# ---------------------------------------------------------------------------


def _find(layout, component_id):
    stack = [layout]
    while stack:
        item = stack.pop()
        if isinstance(item, (list, tuple)):
            stack.extend(item)
            continue
        if getattr(item, "id", None) == component_id:
            return item
        children = getattr(item, "children", None)
        if children is not None and not isinstance(children, (str, int, float)):
            stack.append(children)
    raise AssertionError(f"{component_id} is not in the layout")


class TestWiring:
    def test_the_replay_job_handle_survives_a_reload(self, app_module):
        store = _find(app_module.app.layout, "replay-range-job-store")
        assert store.storage_type == "session"

    def test_the_scan_poll_starts_enabled_so_it_can_reconcile(self, app_module):
        assert _find(app_module.app.layout, "data-library-scan-poll").disabled is False

    def test_the_guard_is_in_the_layout_and_listens_to_both_job_stores(self, app_module):
        _find(app_module.app.layout, leave_guard.ARMED_STORE_ID)
        _find(app_module.app.layout, leave_guard.POLL_ID)
        inputs = {
            entry["id"]
            for spec in app_module.app._callback_list
            if spec["output"] == f"{leave_guard.ARMED_STORE_ID}.data"
            for entry in spec["inputs"]
        }
        assert set(leave_guard.JOB_STORE_IDS) <= inputs

    def test_the_clientside_hook_names_a_function_the_asset_defines(self, app_module):
        hooks = [
            spec["clientside_function"]
            for spec in app_module.app._callback_list
            if spec.get("clientside_function")
            and spec["clientside_function"]["namespace"] == "leave_guard"
        ]
        assert len(hooks) == 1
        asset = (LIVE_ROOT / "assets" / "leave_guard.js").read_text()
        assert f"dash_clientside.{hooks[0]['namespace']}" in asset
        assert f"{hooks[0]['function_name']}:" in asset
        assert "beforeunload" in asset
