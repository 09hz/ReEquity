"""IB history range requests ask for the window, not the default duration (bd ReEquity-6oq).

A Watch replay range load fetches one trading day at a time. Each day used to
ask IBKR for the timeframe's full default duration ending at that day (1 hour:
30 D, ~210 rows) and keep 7, so a 25-day range downloaded ~30x the bars it
needed and ran into IBKR pacing limits.

No network and no IBKR: RealTimeIB talks to an in-memory IB stand-in that
records each durationStr and answers with RTH hourly bars for the weekdays in
[end - N calendar days, end). Calendar days are the narrowest reading of
IB's "N D" (IB counts trading days, which reaches further back), so coverage
proven here holds against the real gateway too.
"""
from __future__ import annotations

from datetime import date, datetime, timedelta

import pandas as pd
from ib_async import BarData, Stock

from core.ReplayModule import ReplayEngine
from core.RealTime import RealTimeIB
from services.bar_store import BarStore
from services.market_data.ibkr_provider import IBKRMarketDataProvider
from services.replay_service import ReplayService

HOURLY_STARTS = [(9, 30), (10, 30), (11, 30), (12, 30), (13, 30), (14, 30), (15, 30)]
# The per-request ceiling the adapter already used for 1 hour bars.
MAX_HOURLY_DAYS = 30


class _FakeIB:
    def __init__(self) -> None:
        self.requests: list[tuple[str, str]] = []

    def qualifyContracts(self, contract):
        return [contract]

    def sleep(self, _seconds):
        return None

    def reqHistoricalData(self, contract, *, endDateTime, durationStr, barSizeSetting, **_):
        assert barSizeSetting == "1 hour"
        self.requests.append((endDateTime, durationStr))
        count, unit = durationStr.split()
        assert unit == "D", durationStr
        assert int(count) <= MAX_HOURLY_DAYS, f"over the per-request limit: {durationStr}"

        end = datetime.strptime(endDateTime, "%Y%m%d %H:%M:%S")
        start = end - timedelta(days=int(count))
        bars = []
        day = start.date()
        while day <= end.date():
            if day.weekday() < 5:
                for hour, minute in HOURLY_STARTS:
                    ts = datetime(day.year, day.month, day.day, hour, minute)
                    if start <= ts < end:
                        bars.append(BarData(date=ts, open=1, high=2, low=0.5, close=1.5, volume=10))
            day += timedelta(days=1)
        return bars


def _rt() -> tuple[RealTimeIB, _FakeIB]:
    rt = RealTimeIB()
    fake = _FakeIB()
    rt.ib = fake
    rt._contracts["MSFT"] = Stock("MSFT", "SMART", "USD", primaryExchange="NASDAQ")
    return rt, fake


def _weekdays(first: date, last: date) -> list[date]:
    return [d.date() for d in pd.date_range(first, last) if d.weekday() < 5]


def test_one_day_window_requests_one_day_once() -> None:
    rt, fake = _rt()

    bars = rt.load_history_range("MSFT", "1 hour", datetime(2026, 11, 4), datetime(2026, 11, 5))

    assert [duration for _, duration in fake.requests] == ["1 D"]
    assert len(bars) == 7
    assert set(pd.to_datetime(bars["time"]).dt.date) == {date(2026, 11, 4)}


def test_multi_week_window_is_chunked_and_fully_covered() -> None:
    rt, fake = _rt()
    start, end = datetime(2026, 11, 2), datetime(2026, 12, 5)  # 33 calendar days

    bars = rt.load_history_range("MSFT", "1 hour", start, end)

    durations = [duration for _, duration in fake.requests]
    assert durations[0] == "30 D"
    assert len(durations) == 2, durations
    per_day = pd.to_datetime(bars["time"]).dt.date.value_counts().to_dict()
    expected = _weekdays(date(2026, 11, 2), date(2026, 12, 4))
    assert sorted(per_day) == expected
    assert set(per_day.values()) == {7}


def test_replay_range_load_asks_ibkr_for_one_day_per_day(tmp_path) -> None:
    rt, fake = _rt()
    service = ReplayService(IBKRMarketDataProvider(rt), ReplayEngine(), BarStore(tmp_path))

    out = service.load_date_range("MSFT", "2026-11-02", "2026-11-06", timeframe="1 hour")

    assert [duration for _, duration in fake.requests] == ["1 D"] * 5
    assert len(out) == 5 * 7
