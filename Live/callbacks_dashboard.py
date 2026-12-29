"""Markets (dashboard) callbacks.

Moved out of Live/callbacks.py (bd ReEquity-37j.4): the symbol dropdown options
and pair title (both read by the Markets and Watch screens), the load status
and saved dashboard state, the auto-load of the selected symbol, the dashboard
chart interaction state and the live dashboard chart renderer.

These callbacks were registered in three places, with watch and replay
callbacks between them, so there are three register functions.
register_callbacks() in callbacks.py calls each one at the position its code
used to occupy, so the callback registration order is unchanged.
"""
from __future__ import annotations

import pandas as pd
from dash import Input, Output, State, html, no_update, ctx

from config import DEFAULT_SYMBOL, DEFAULT_TIMEFRAME
from ui.chart_theme import empty_figure, empty_panel_message
from utils.chart_utils import create_candlestick_figure

from callbacks_common import (
    CallbackContext,
    _apply_chart_view,
    _build_metrics_strip,
    _build_stats_grid_from_bars,
    _clean_relayout_range,
    _default_chart_state,
    _range_key_from_button,
    _safe_range_key,
)


def register_dashboard_symbol_callbacks(app, context: CallbackContext):
    """Symbol dropdown options, pair title, load status, saved dashboard state."""
    rt = context.rt
    symbol_options = context.symbol_options

    def _symbol_dropdown_options(selected_symbol=None, search_value=None, limit=80):
        selected = (selected_symbol or DEFAULT_SYMBOL).upper().strip()
        query = (search_value or "").strip().lower()
        selected_option = None
        scored_matches = []

        for option in symbol_options or []:
            value = str(option.get("value", "")).upper()
            label = str(option.get("label", ""))
            search = str(option.get("search", ""))
            haystack = f"{value} {label} {search}".lower()

            if value == selected:
                selected_option = option

            if not query:
                continue

            if value.lower().startswith(query):
                score = 0
            elif label.lower().startswith(query):
                score = 1
            elif query in haystack:
                score = 2
            else:
                continue

            scored_matches.append((score, value, option))

        results = []
        seen = set()

        if selected_option is None and selected:
            selected_option = {"label": selected, "value": selected, "search": selected}

        if selected_option is not None:
            selected_value = str(selected_option.get("value", "")).upper()
            results.append(selected_option)
            seen.add(selected_value)

        for _, value, option in sorted(scored_matches, key=lambda item: (item[0], item[1])):
            if value in seen:
                continue
            results.append(option)
            seen.add(value)
            if len(results) >= limit:
                break

        return results

    @app.callback(
        Output("symbol-dropdown", "options"),
        Output("watch-symbol-dropdown", "options"),
        Input("symbol-dropdown", "search_value"),
        Input("watch-symbol-dropdown", "search_value"),
        Input("symbol-dropdown", "value"),
        Input("watch-symbol-dropdown", "value"),
        Input("main-tabs", "value"),
        prevent_initial_call=False,
    )
    def hydrate_symbol_dropdown_options(
            dashboard_search,
            watch_search,
            dashboard_symbol,
            watch_symbol,
            active_tab,
    ):
        dashboard_query = dashboard_search if active_tab == "dashboard" else None
        watch_query = watch_search if active_tab == "watch" else None
        return (
            _symbol_dropdown_options(dashboard_symbol, dashboard_query),
            _symbol_dropdown_options(watch_symbol, watch_query),
        )

    @app.callback(
        Output("pair-title", "children"),
        Input("active-symbol", "data"),
        Input("main-tabs", "value"),
        Input("watch-symbol-dropdown", "value"),
        Input("symbol-dropdown", "value"),
        State("watch-state", "data"),
        State("dashboard-state", "data"),
    )
    def update_pair_title(
            active_symbol,
            active_tab,
            watch_symbol,
            dashboard_symbol_dropdown,
            watch_state,
            dashboard_state,
    ):
        if active_tab == "watch":
            symbol = (
                    watch_symbol
                    or (watch_state or {}).get("symbol")
                    or DEFAULT_SYMBOL
            )
        else:
            symbol = (
                    active_symbol
                    or dashboard_symbol_dropdown
                    or (dashboard_state or {}).get("symbol")
                    or DEFAULT_SYMBOL
            )

        symbol = str(symbol).upper().strip()
        company = rt.get_company_name(symbol)
        return f"{symbol} / {company}"

    @app.callback(
        Output("load-status-text", "children"),
        Input("load-status", "data"),
    )
    def show_load_status(status):
        return status

    @app.callback(
        Output("dashboard-state", "data"),
        Input("symbol-dropdown", "value"),
        Input("timeframe-dropdown", "value"),
        State("dashboard-state", "data"),
        prevent_initial_call=True,
    )
    def save_dashboard_state(symbol, timeframe, current_state):
        state = dict(current_state or {})
        if symbol:
            state["symbol"] = symbol
        if timeframe:
            state["timeframe"] = timeframe
        return state



def register_dashboard_chart_state_callbacks(app, context: CallbackContext):
    """Auto-load of the selected symbol and the dashboard chart interaction state."""
    rt = context.rt

    @app.callback(
        Output("active-symbol", "data"),
        Output("load-status", "data"),
        Input("symbol-dropdown", "value"),
        State("active-symbol", "data"),
        prevent_initial_call=True,
    )
    def auto_load_symbol(symbol, current_active_symbol):
        if not symbol:
            return no_update, "No symbol selected"

        try:
            symbol = rt._sanitize_symbol(symbol)

            if symbol == current_active_symbol:
                return no_update, no_update

            rt.request_symbol(symbol)
            return symbol, f"Loading live data for {symbol}"
        except Exception as exc:
            return no_update, f"Error: {exc}"
    # ------------------------------------------------------------
    # Dashboard chart interaction state
    # ------------------------------------------------------------
    @app.callback(
        Output("dashboard-chart-state", "data"),
        Input("dashboard-live-mode", "n_clicks"),
        Input("dashboard-reset-view", "n_clicks"),
        Input("dashboard-range-1d", "n_clicks"),
        Input("dashboard-range-1w", "n_clicks"),
        Input("dashboard-range-1m", "n_clicks"),
        Input("dashboard-range-3m", "n_clicks"),
        Input("dashboard-range-1y", "n_clicks"),
        Input("dashboard-range-5y", "n_clicks"),
        Input("dashboard-range-max", "n_clicks"),
        Input("live-chart", "relayoutData"),
        State("dashboard-chart-state", "data"),
        prevent_initial_call=True,
    )
    def update_dashboard_chart_state(*args):
        current_state = dict(args[-1] or _default_chart_state())
        relayout_data = args[-2]
        trigger_id = ctx.triggered_id

        if trigger_id in {"dashboard-live-mode", "dashboard-reset-view"}:
            return _default_chart_state(current_state.get("range_key", "1D"))

        if isinstance(trigger_id, str) and trigger_id.startswith("dashboard-range-"):
            range_key = _range_key_from_button(trigger_id, "dashboard-range-", "1D")
            return _default_chart_state(range_key)

        if trigger_id == "live-chart":
            parsed = _clean_relayout_range(relayout_data)
            if parsed is no_update:
                return no_update

            new_state = dict(current_state)
            new_state.update(parsed)
            new_state["range_key"] = current_state.get("range_key", "1D")
            return new_state

        return no_update



def no_candles_view(symbol: str, timeframe: str, range_key: str):
    """Quote strip, figure, metrics and stats for a load that returned no bars.

    A finished result, not a wait: the CSV provider with no files, IBKR
    off-hours or a symbol with no data all land here, and the screen used to
    say "Loading live candles..." forever (bd ReEquity-8j5). The range is
    named so pressing 1D/1W/1Y visibly changes the message.
    """
    message = f"No candles returned for {symbol} ({range_key})"
    fig = empty_figure(message, title=f"{symbol} · {timeframe}")
    fig.update_layout(uirevision=f"dashboard-{symbol}-{timeframe}-empty-{range_key}")
    return (
        # Status only: the pair title beside it names the symbol (bd ReEquity-fmx).
        "LIVE · No candles returned",
        fig,
        # No symbol: the pair title above names it (bd ReEquity-fmx).
        [empty_panel_message(f"No candles returned ({range_key}, interval {timeframe}).")],
        [],
    )


def register_dashboard_callbacks(app, context: CallbackContext):
    """The live dashboard chart, quote strip, metrics strip and stats grid."""
    rt = context.rt
    # In CSV mode RealTimeIB is never started, so it answers "No loaded state"
    # forever and the chart said "Loading live candles..." forever
    # (bd ReEquity-8j5). There the configured provider is the bar source. The
    # IBKR provider wraps this same rt, so it is never asked twice.
    provider = context.market_data_provider
    offline_provider = (
        provider
        if provider is not None and provider is not rt and getattr(provider, "rt", None) is not rt
        else None
    )

    # ------------------------------------------------------------
    # Dashboard
    # ------------------------------------------------------------
    @app.callback(
        Output("quote-strip", "children"),
        Output("live-chart", "figure"),
        Output("dashboard-metrics-strip", "children"),
        Output("dashboard-stats-grid", "children"),
        Input("ui-interval", "n_intervals"),
        Input("active-symbol", "data"),
        Input("timeframe-dropdown", "value"),
        Input("dashboard-chart-state", "data"),
        Input("main-tabs", "value"),
        prevent_initial_call=False,
    )
    def render_dashboard_chart(
            _n,
            active_symbol,
            timeframe,
            dashboard_chart_state,
            active_tab,
    ):
        """
        Dashboard-only live renderer.

        This intentionally does NOT touch Watch/replay/paper callbacks.
        It requests the symbol defensively and waits cleanly if RealTimeIB
        has not created the loaded state yet.
        """
        if active_tab != "dashboard":
            # The quote strip quotes the Markets screen and nothing refreshes
            # it anywhere else, so clear it on leaving rather than leave a
            # frozen "LIVE" quote in the top bar (bd ReEquity-5yb). Only on
            # the screen change: ticks elsewhere send nothing.
            strip = "" if ctx.triggered_id == "main-tabs" else no_update
            return strip, no_update, no_update, no_update

        try:
            trigger_id = ctx.triggered_id
            symbol = (active_symbol or DEFAULT_SYMBOL).upper().strip()
            timeframe = timeframe or DEFAULT_TIMEFRAME
            company_name = rt.get_company_name(symbol)

            # Request live data when the dashboard is entered or the symbol changes,
            # not on every 500ms render tick.
            if trigger_id in {None, "main-tabs", "active-symbol", "timeframe-dropdown"}:
                try:
                    rt.request_symbol(symbol)
                except Exception as req_exc:
                    print(f"[DASHBOARD REQUEST WARNING] {symbol}: {req_exc}", flush=True)

            # RealTimeIB can briefly lag after a symbol switch.
            # Instead of throwing "No loaded state", show a loading chart and retry
            # on the next ui-interval tick.
            state = dashboard_chart_state or {}
            range_key = _safe_range_key(state.get("range_key"), "1D")

            try:
                snap = rt.get_snapshot(symbol, timeframe)
            except Exception as snapshot_exc:
                msg = str(snapshot_exc)

                if "No loaded state" in msg and offline_provider is not None:
                    snap = offline_provider.get_snapshot(symbol, timeframe)
                elif "No loaded state" in msg:
                    try:
                        rt.request_symbol(symbol)
                    except Exception:
                        pass

                    # Only IBKR gets here: the request is queued and has not
                    # answered yet, so this one really is a wait.
                    fig = empty_figure(
                        f"Loading live candles for {symbol}...",
                        title=f"{symbol} · {timeframe}",
                    )
                    # The quote strip sits beside the pair title, which already
                    # names the symbol: it carries only the live status, not a
                    # second "Company (SYM)" in monospace (bd ReEquity-fmx, L5).
                    quote_text = "LIVE · Loading live data..."

                    # No symbol line: the top bar names it (bd ReEquity-fmx).
                    metrics = [html.Div("Waiting for live candles...", className="metric-muted")]

                    stats = [
                        html.Div(
                            className="stat-card",
                            children=[
                                html.Div("Waiting for bars...", className="stat-label")
                            ],
                        )
                    ]

                    return quote_text, fig, metrics, stats

                else:
                    raise

            bars = snap.bars.copy() if snap.bars is not None else pd.DataFrame()

            if bars is not None and not bars.empty:
                bars["time"] = pd.to_datetime(
                    bars["time"],
                    errors="coerce",
                    format="mixed",
                )
                bars = bars.dropna(
                    subset=["time", "open", "high", "low", "close"]
                ).copy()

            if bars is None or bars.empty:
                return no_candles_view(symbol, timeframe, range_key)

            latest_time = str(bars.iloc[-1]["time"])
            latest_open = float(bars.iloc[-1]["open"])
            latest_high = float(bars.iloc[-1]["high"])
            latest_low = float(bars.iloc[-1]["low"])
            latest_close = float(bars.iloc[-1]["close"])
            current_price = float(snap.last) if snap.last is not None else latest_close

            mode = state.get("mode", "live")
            redraw_key = (
                f"{symbol}-{timeframe}-{mode}-{range_key}-"
                f"{len(bars)}-{latest_time}-{latest_open}-{latest_high}-"
                f"{latest_low}-{latest_close}"
            )

            if (
                trigger_id == "ui-interval"
                and getattr(render_dashboard_chart, "_last_redraw_key", None) == redraw_key
            ):
                updated = snap.updated_at.strftime("%H:%M:%S") if snap.updated_at else "--:--:--"
                quote_text = (
                    f"LIVE · Updated {updated} · "
                    f"Last {current_price:,.2f}"
                )
                open_val = float(bars.iloc[0]["open"])
                metrics = _build_metrics_strip(
                    symbol,
                    company_name,
                    current_price,
                    open_val,
                    snap.updated_at,
                )
                return quote_text, no_update, metrics, no_update

            fig = create_candlestick_figure(
                bars,
                symbol,
                timeframe,
                current_price=current_price,
            )

            fig = _apply_chart_view(
                fig,
                bars,
                dashboard_chart_state,
                default_range="1D",
            )

            try:
                if fig.data:
                    for trace in fig.data:
                        if hasattr(trace, "x") and trace.x is not None:
                            trace.x = list(trace.x)
                        if hasattr(trace, "open") and trace.open is not None:
                            trace.open = [float(x) for x in trace.open]
                        if hasattr(trace, "high") and trace.high is not None:
                            trace.high = [float(x) for x in trace.high]
                        if hasattr(trace, "low") and trace.low is not None:
                            trace.low = [float(x) for x in trace.low]
                        if hasattr(trace, "close") and trace.close is not None:
                            trace.close = [float(x) for x in trace.close]
            except Exception as trace_exc:
                print(f"[DASHBOARD TRACE NORMALIZE WARNING] {trace_exc}", flush=True)

            fig.update_layout(
                uirevision=f"dashboard-{symbol}-{timeframe}-{mode}-{range_key}",
                datarevision=redraw_key,
                dragmode="pan",
                title={
                    "text": f"{symbol} · {timeframe}",
                    "x": 0.02,
                    "xanchor": "left",
                },
            )

            updated = snap.updated_at.strftime("%H:%M:%S") if snap.updated_at else "--:--:--"
            quote_text = (
                f"LIVE · Updated {updated} · "
                f"Last {current_price:,.2f}"
            )

            open_val = float(bars.iloc[0]["open"])

            metrics = _build_metrics_strip(
                symbol,
                company_name,
                current_price,
                open_val,
                snap.updated_at,
            )

            stats = _build_stats_grid_from_bars(bars)

            render_dashboard_chart._last_redraw_key = redraw_key
            return quote_text, fig, metrics, stats

        except Exception as exc:
            print(f"[DASHBOARD RENDER ERROR] {exc}", flush=True)
            fig = empty_figure(f"Markets chart error: {exc}")
            return f"Markets chart error: {exc}", fig, [], []
