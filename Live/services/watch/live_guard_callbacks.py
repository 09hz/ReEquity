from __future__ import annotations

from dash import Input, Output, html

from services.market_calendar.live_trading_day import get_watch_live_trading_day_status


def _build_guard_banner(status):
    title = "Live mode available " if status.allowed else "Live mode disabled "
    detail = f"{status.today} ({status.weekday}) - {status.reason}"
    if not status.allowed:
        detail = detail + " Use Replay or CSV/local data."

    return html.Div(
        [
            html.Span(title, className="watch-live-guard-title"),
            html.Span(detail, className="watch-live-guard-detail"),
        ],
        className="watch-live-guard-inner",
    )


def register_watch_live_guard_callbacks(app):
    """Advise whether live data is available. Advisory only — see below.

    This callback deliberately does NOT disable the symbol or timeframe
    selectors (bd ReEquity-xi0). It used to, whenever the market was closed,
    while the banner it renders says "Use Replay or CSV/local data." — so it
    disabled the two controls Replay requires and bricked the fallback it was
    recommending, on every weekend and market holiday.

    Replay needs no live market: it reads cache/replay/<SYMBOL>/<interval>/
    <date>.parquet through CsvBarProvider / bar_store, and that store is
    populated. Gating symbol SELECTION on the market calendar confuses "live
    data is unavailable" with "you may not look at this symbol".

    Anything that genuinely must not run out of hours should be gated at its
    own call site, not by removing the user's ability to choose a symbol. Note
    this callback fires on ui-interval (UI_INTERVAL_MS = 500), so it re-asserts
    its outputs twice a second: a competing callback that tried to re-enable a
    control here would lose the race and would also be a rule-6 duplicate.
    Covered by tests/test_watch_replay_controls.py.
    """

    @app.callback(
        Output("watch-live-guard-banner", "children"),
        Output("watch-live-guard-banner", "className"),
        Input("ui-interval", "n_intervals"),
    )
    def _watch_live_guard(_n_intervals):
        status = get_watch_live_trading_day_status()
        class_name = (
            "watch-live-guard-banner watch-live-guard-open"
            if status.allowed
            else "watch-live-guard-banner watch-live-guard-closed"
        )
        return _build_guard_banner(status), class_name
