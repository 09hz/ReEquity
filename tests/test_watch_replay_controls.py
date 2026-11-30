"""Watch tab control-gating tests.

Protects the fix for bd ReEquity-xi0: the live-market guard used to disable the
symbol and timeframe selectors whenever the market was closed, while its own
banner told the user to "Use Replay or CSV/local data" — disabling the controls
that Replay requires. Replay reads local parquet from cache/replay/ and needs no
live market, so selecting a symbol must remain possible when the market is shut.
"""
from __future__ import annotations

from datetime import date

import pytest
from dash import Dash

from services.market_calendar.live_trading_day import (
    get_watch_live_trading_day_status,
)
from services.watch.live_guard_callbacks import (
    _build_guard_banner,
    register_watch_live_guard_callbacks,
)

SATURDAY = date(2026, 11, 28)
WEEKDAY = date(2026, 11, 24)  # Tuesday


def _guard_callback(app: Dash):
    """Return the single callback registered by the live guard."""
    matches = [
        spec
        for key, spec in app.callback_map.items()
        if "watch-live-guard-banner" in key
    ]
    assert len(matches) == 1, f"expected exactly one live-guard callback, got {len(matches)}"
    return matches[0]


def _output_ids(app: Dash) -> set[str]:
    """Component.prop ids this guard writes to.

    Dash joins multi-output keys with '...', so splitting on '..' leaves a
    leading '.' on every element after the first. Stripping only whitespace
    makes every startswith() check below silently false — i.e. a vacuous test.
    Strip dots.
    """
    ids = set()
    for key in app.callback_map:
        if "watch-live-guard-banner" not in key:
            continue
        for part in key.split(".."):
            part = part.strip().strip(".")
            if part:
                ids.add(part)
    return ids


def test_calendar_still_reports_the_market_closed_on_a_weekend():
    """The calendar itself is correct and must keep working — we are not
    weakening the market-closed detection, only what it is applied to."""
    status = get_watch_live_trading_day_status(SATURDAY)
    assert status.allowed is False
    assert "weekend" in status.reason.lower()

    open_status = get_watch_live_trading_day_status(WEEKDAY)
    assert open_status.allowed is True


def test_guard_does_not_disable_the_symbol_selector():
    """The regression that would have caught bd ReEquity-xi0.

    Replay needs the symbol selector. The live-market guard must not own the
    ``disabled`` property of either selector.
    """
    app = Dash(__name__, suppress_callback_exceptions=True)
    register_watch_live_guard_callbacks(app)

    outputs = _output_ids(app)
    offenders = {
        o
        for o in outputs
        if o.startswith(("watch-symbol-dropdown", "watch-timeframe-dropdown"))
        and o.endswith(".disabled")
    }
    assert not offenders, (
        "the live-market guard must not disable the symbol/timeframe selectors "
        f"— Replay depends on them; found {sorted(offenders)}"
    )


def test_guard_still_warns_when_the_market_is_closed():
    """Removing the disabling must not remove the advisory banner."""
    app = Dash(__name__, suppress_callback_exceptions=True)
    register_watch_live_guard_callbacks(app)

    _guard_callback(app)  # still exactly one guard callback registered

    closed = _build_guard_banner(get_watch_live_trading_day_status(SATURDAY))
    text = str(closed).lower()

    assert "replay" in text, (
        f"expected the closed-market banner to still point at Replay; got {closed!r}"
    )
