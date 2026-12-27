"""The Watch stats grid reports the whole session, not the selected interval.

bd ReEquity-ej2. render_watch_stats_grid used to resample the session's
1-minute bars to the interval in watch-timeframe-dropdown, then hand them to
_build_stats_grid_from_bars, which shows the first open, the highest high, the
lowest low, the last close and the summed volume. Resampling preserves all five,
so the grid was identical at every interval and the resample did nothing but
cost a groupby on every redraw.

Decision (consistent with bd ReEquity-tp1 for the metrics strip): keep the
whole-session numbers and drop the resample. The interval stays an Input only
so the grid redraws with the rest of the tab; removing it would change the
callback wiring for no behavioural gain.

No IBKR: register_callbacks runs against a bare Dash app with in-memory fakes.
"""

from __future__ import annotations

from contextvars import copy_context

import pandas as pd
import pytest
from dash import Dash
from dash._callback_context import context_value
from dash._utils import AttributeDict

from callbacks import register_callbacks
from services.bar_view_service import BarViewService

INTERVALS = ("1 min", "5 min", "15 min", "30 min", "1 hour", "1 day")


def _session_bars() -> pd.DataFrame:
    """One morning of 1-minute bars, 09:30-10:37, with a mid-session spike."""
    times = pd.date_range("2026-12-22 09:30", "2026-12-22 10:37", freq="1min")
    opens = [100.0 + 0.01 * i for i in range(len(times))]
    highs = [o + 0.05 for o in opens]
    lows = [o - 0.05 for o in opens]
    highs[17] = 107.25  # the session high is not in the last bar
    lows[41] = 95.5  # nor the session low
    return pd.DataFrame(
        {
            "time": times,
            "open": opens,
            "high": highs,
            "low": lows,
            "close": [o + 0.01 for o in opens],
            "volume": [1000 + i for i in range(len(times))],
        }
    )


class _FakeReplay:
    def __init__(self, bars: pd.DataFrame) -> None:
        self._bars = bars

    def info(self) -> dict:
        return {"current_index": len(self._bars), "max_index": len(self._bars), "playing": False}

    def visible_bars(self, limit=None) -> pd.DataFrame:
        return self._bars.tail(limit) if limit else self._bars.copy()


class _FakeRT:
    def get_company_name(self, symbol: str) -> str:
        return f"{symbol} Corp"


@pytest.fixture
def bars():
    return _session_bars()


@pytest.fixture
def app(bars):
    app = Dash(__name__, suppress_callback_exceptions=True)
    register_callbacks(
        app,
        rt=_FakeRT(),
        replay_service=_FakeReplay(bars),
        symbol_options=[],
        timeframe_map={},
    )
    return app


def _callback(app, name: str):
    matches = [
        entry["callback"].__wrapped__
        for entry in app.callback_map.values()
        if entry.get("callback") is not None and entry["callback"].__wrapped__.__name__ == name
    ]
    assert len(matches) == 1, f"{name}: {len(matches)} callbacks registered"
    return matches[0]


def _call(fn, prop_id: str, *args):
    def run():
        context_value.set(AttributeDict(triggered_inputs=[{"prop_id": prop_id, "value": None}]))
        return fn(*args)

    return copy_context().run(run)


def _render_grid(app, interval: str) -> list[tuple[str, str]]:
    render = _callback(app, "render_watch_stats_grid")
    tiles = _call(
        render,
        "watch-timeframe-dropdown.value",
        None,  # replay-render-trigger
        None,  # watch-load-request
        interval,
        None,  # ui-interval
        "watch",
        "SPY",
        "replay",
        "2026-12-22",
    )
    return [(tile.children[0].children, tile.children[1].children) for tile in tiles]


def test_the_grid_reports_the_whole_session(app, bars):
    assert _render_grid(app, "1 min") == [
        ("Open", f"{bars.iloc[0]['open']:,.2f}"),
        ("High", "107.25"),
        ("Low", "95.50"),
        ("Close", f"{bars.iloc[-1]['close']:,.2f}"),
        ("Volume", f"{bars['volume'].sum():,.0f}"),
    ]


@pytest.mark.parametrize("interval", INTERVALS[1:])
def test_selecting_another_interval_does_not_change_the_grid(app, interval):
    assert _render_grid(app, interval) == _render_grid(app, "1 min")


@pytest.mark.parametrize("interval", INTERVALS)
def test_the_grid_does_not_resample(app, monkeypatch, interval):
    """The resample was pure cost: nothing it produced reached the screen."""
    calls: list[str] = []
    original = BarViewService.resample_bars

    def spy(self, df, timeframe, *args, **kwargs):
        calls.append(timeframe)
        return original(self, df, timeframe, *args, **kwargs)

    monkeypatch.setattr(BarViewService, "resample_bars", spy)
    _render_grid(app, interval)
    assert calls == [], f"render_watch_stats_grid resampled to {calls}"
