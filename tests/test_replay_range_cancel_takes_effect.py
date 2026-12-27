"""Cancel stops a replay range load after the day in flight (bd ReEquity-7zv).

The range loader fetches one trading day per provider request. Cancel used to
be checked only before and after the whole range, so pressing it mid-load did
nothing until every remaining day had been fetched, and the Watch overlay kept
saying "loading" with the button still live: it looked stuck.

No network and no IBKR: the provider is an in-memory stub that blocks on one
day so the test can press Cancel while that day is in flight.
"""
from __future__ import annotations

import threading
import time

import pandas as pd

from core.ReplayModule import ReplayEngine
from services.bar_store import BarStore
from services.replay.range_job_manager import ReplayRangeJobManager
from services.replay_service import ReplayService

# Monday 2025-03-03 through Friday 2025-03-14: ten trading days.
START, END = "2025-03-03", "2025-03-14"
BLOCK_ON = "2025-03-04"


class _GatedBars:
    """One hourly bar per requested day; the BLOCK_ON day waits for a gate."""

    def __init__(self) -> None:
        self.gate = threading.Event()
        self.in_flight = threading.Event()
        self.requested: list[str] = []

    def sanitize_symbol(self, symbol: str) -> str:
        return symbol.upper().strip()

    def get_history(self, *, symbol, timeframe, start, end):
        day = start.date().isoformat()
        self.requested.append(day)
        if day == BLOCK_ON:
            self.in_flight.set()
            assert self.gate.wait(10)
        return pd.DataFrame(
            [{"time": start, "open": 1.0, "high": 2.0, "low": 0.5, "close": 1.5, "volume": 10}]
        )


def _wait(manager, job_id, predicate, timeout=10.0):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        snapshot = manager.get(job_id)
        if predicate(snapshot):
            return snapshot
        time.sleep(0.01)
    raise AssertionError(f"condition not reached; last snapshot: {manager.get(job_id)}")


def _start(tmp_path):
    provider = _GatedBars()
    service = ReplayService(provider, ReplayEngine(), BarStore(tmp_path))
    manager = ReplayRangeJobManager()
    job = manager.start_for_replay_service(
        replay_service=service, symbol="MSFT", timeframe="1 hour", start_date=START, end_date=END
    )
    assert provider.in_flight.wait(10)
    return provider, service, manager, job


def test_cancel_mid_range_ends_the_job_without_fetching_the_rest(tmp_path) -> None:
    provider, service, manager, job = _start(tmp_path)
    try:
        manager.cancel(job.job_id)
    finally:
        provider.gate.set()

    done = _wait(manager, job.job_id, lambda s: s.done)

    assert done.status == "cancelled", (done.status, done.error)
    assert provider.requested == ["2025-03-03", BLOCK_ON]
    # A cancelled load leaves the replay engine as it was.
    assert service.current_symbol != "MSFT" or service.current_replay_end_date != END


def test_a_requested_cancel_is_visible_while_the_day_in_flight_finishes(tmp_path) -> None:
    provider, _service, manager, job = _start(tmp_path)
    try:
        pending = manager.cancel(job.job_id)
        assert pending.status == "running"
        assert pending.cancel_requested is True
    finally:
        provider.gate.set()

    done = _wait(manager, job.job_id, lambda s: s.done)
    assert done.status == "cancelled"


def test_the_watch_poll_stops_offering_cancel_once_it_was_pressed(tmp_path) -> None:
    from callbacks_common import _replay_job_cancel_pending_view

    provider, _service, manager, job = _start(tmp_path)
    try:
        label, cancel_disabled = _replay_job_cancel_pending_view(manager.cancel(job.job_id))
    finally:
        provider.gate.set()

    assert cancel_disabled is True
    assert "Cancelling" in label
