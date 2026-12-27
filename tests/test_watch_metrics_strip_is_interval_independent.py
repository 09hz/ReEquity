"""The Watch metrics strip reports the latest price, not the selected interval.

bd ReEquity-tp1. render_watch_metrics_strip takes watch-timeframe-dropdown.value
as an Input and used to assign it to ``display_timeframe`` without ever reading
it (ruff F841). The question was whether the strip should be computed on the
bars of the selected interval.

It should not, and these tests pin why. The strip shows three things: the last
price, the change since the session open, and when the data was last updated.
Resampling 1-minute bars into 5-minute, hourly or daily bars keeps the first
open and the last close, so price and change are identical at every interval.
The only value resampling would change is "Updated": it would become the
*start* of the last bucket (10:00 for an hourly bar that contains 10:37, 12:00
AM for a daily bar), which misreports the age of the data. The interval Input
therefore only triggers a redraw; the dead assignment was deleted.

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

INTERVALS = ("1 min", "5 min", "15 min", "30 min", "1 hour", "1 day")


def _session_bars() -> pd.DataFrame:
    """One morning of 1-minute bars, 09:30-10:37, rising one cent a minute."""
    times = pd.date_range("2026-12-22 09:30", "2026-12-22 10:37", freq="1min")
    opens = [100.0 + 0.01 * i for i in range(len(times))]
    return pd.DataFrame(
        {
            "time": times,
            "open": opens,
            "high": [o + 0.05 for o in opens],
            "low": [o - 0.05 for o in opens],
            "close": [o + 0.01 for o in opens],
            "volume": [1000] * len(times),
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


def _strip_text(children) -> list[str]:
    return [str(child.children) for child in children]


def _render_strip(app, interval: str) -> list[str]:
    render = _callback(app, "render_watch_metrics_strip")
    children = _call(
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
    return _strip_text(children)


def test_the_strip_reports_the_latest_one_minute_bar(app, bars):
    last_close = float(bars.iloc[-1]["close"])
    change = last_close - float(bars.iloc[0]["open"])

    text = _render_strip(app, "1 min")

    assert text[0] == f"{last_close:,.2f} USD"
    assert text[1].startswith(f"{change:+.2f} ")
    assert text[2] == "SPY · SPY Corp"
    assert text[3] == "Updated Tuesday, 10:37 AM"


@pytest.mark.parametrize("interval", INTERVALS[1:])
def test_selecting_another_interval_does_not_change_the_strip(app, interval):
    assert _render_strip(app, interval) == _render_strip(app, "1 min")


def test_the_updated_time_is_not_the_start_of_the_last_bucket(app):
    """The regression a resampled strip would introduce: an hourly bar that
    contains 10:37 starts at 10:00, and a daily bar at midnight."""
    assert _render_strip(app, "1 hour")[3] == "Updated Tuesday, 10:37 AM"
    assert _render_strip(app, "1 day")[3] == "Updated Tuesday, 10:37 AM"
