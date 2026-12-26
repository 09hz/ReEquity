"""The KEY SERIES panel loads its series on a bounded pool (bd ReEquity-oyh).

A slow series must not hold the panel, a dead one must be cut off with its own
error card, and the pool must stay small because FRED rate-limits. Every fetch
here is a fake; nothing touches a network.
"""

from __future__ import annotations

import threading
import time

import pytest

from services.research.series import EconomicSeries, Observation
from services.research.trends.key_series import KEY_SERIES, WORKERS, build_key_series

FETCH_SECONDS = 0.2


def _series(series_id):
    dates = [f"{2016 + n // 12}-{n % 12 + 1:02d}-01" for n in range(132)]
    return EconomicSeries(
        source="FRED", series_id=series_id, title="", units="", seasonal_adjustment="",
        frequency="M",
        observations=tuple(Observation(d, 100.0 + n) for n, d in enumerate(dates)),
        source_url="https://example.invalid", retrieved_at="2026-01-02T03:04:05+00:00",
    )


@pytest.fixture
def release():
    """An event that hanging fakes wait on; set at teardown so no thread outlives the test."""
    event = threading.Event()
    yield event
    event.set()


def test_slow_series_load_concurrently_not_one_after_another():
    def slow(descriptor, series_id):
        time.sleep(FETCH_SECONDS)
        return _series(series_id)

    began = time.monotonic()
    cards = build_key_series(fetch=slow)
    elapsed = time.monotonic() - began

    serial = len(KEY_SERIES) * FETCH_SECONDS
    assert all(not card.error for card in cards), [card.error for card in cards if card.error]
    assert elapsed < serial / 2, f"{elapsed:.2f}s for twelve {FETCH_SECONDS}s fetches; serial is {serial:.1f}s"


def test_no_more_than_the_pool_size_fetch_at_once():
    lock = threading.Lock()
    running = 0
    peak = 0

    def counted(descriptor, series_id):
        nonlocal running, peak
        with lock:
            running += 1
            peak = max(peak, running)
        time.sleep(0.05)
        with lock:
            running -= 1
        return _series(series_id)

    build_key_series(fetch=counted)
    assert 1 < peak <= WORKERS


def test_a_hanging_series_is_cut_off_and_the_rest_still_render(release):
    def one_hangs(descriptor, series_id):
        if series_id == "UNRATE":
            release.wait(10)
        return _series(series_id)

    began = time.monotonic()
    cards = build_key_series(fetch=one_hangs, timeout_seconds=0.5)
    elapsed = time.monotonic() - began

    assert elapsed < 2.0, f"the panel waited {elapsed:.2f}s on a series with a 0.5s timeout"
    hung = [card for card in cards if card.error]
    assert [card.series_id for card in hung] == ["UNRATE"]
    assert "no answer within 0.5 seconds" in hung[0].error
    assert hung[0].value is None
    assert all(card.value is not None for card in cards if card.series_id != "UNRATE")


def test_series_queued_behind_hung_workers_are_reported_not_waited_on_forever(release):
    """A hung thread keeps its pool slot, so the queue behind it never starts.

    Without a panel-wide cap the callback would wait for those forever.
    """
    def all_hang(descriptor, series_id):
        release.wait(10)
        return _series(series_id)

    began = time.monotonic()
    cards = build_key_series(fetch=all_hang, workers=2, timeout_seconds=0.2)
    elapsed = time.monotonic() - began

    assert elapsed < 3.0, f"the panel waited {elapsed:.2f}s"
    assert len(cards) == len(KEY_SERIES)
    assert all(card.error and card.value is None for card in cards)
    assert sum("no answer within" in card.error for card in cards) == 2
    assert sum("ran out of time" in card.error for card in cards) == len(KEY_SERIES) - 2


def test_cards_keep_panel_order_when_fetches_finish_in_reverse():
    order = {spec.series_id: index for index, spec in enumerate(KEY_SERIES)}

    def reverse(descriptor, series_id):
        time.sleep(0.02 * (len(KEY_SERIES) - order[series_id]))
        return _series(series_id)

    cards = build_key_series(fetch=reverse)
    assert [card.series_id for card in cards] == [spec.series_id for spec in KEY_SERIES]
