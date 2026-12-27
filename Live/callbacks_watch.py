"""Watch screen callbacks: saved state, chart interaction state, chart, metrics.

Moved out of Live/callbacks.py (bd ReEquity-37j.4): the saved Watch state, the
Watch chart interaction state, the Watch chart renderer (candles, paper trade
markers, Strategy Lab overlays) and the Watch metrics strip and stats grid.
The replay loader, controls and clock are in callbacks_replay.py.

These callbacks were registered in four places, with dashboard, replay and
strategy callbacks between them, so there are four register functions.
register_callbacks() in callbacks.py calls each one at the position its code
used to occupy, so the callback registration order is unchanged.
"""
from __future__ import annotations

from datetime import datetime

import pandas as pd
from dash import Input, Output, State, no_update, ctx

from config import DEFAULT_SYMBOL

try:
    from services.watch_chart_state import normalize_watch_chart_state_for_render
except Exception:
    normalize_watch_chart_state_for_render = None

from callbacks_common import (
    CallbackContext,
    REPLAY_ACTIVE_RENDER_BAR_LIMIT,
    _build_stats_grid_from_bars,
    _build_watch_metrics_strip,
    _clean_relayout_range,
    _default_chart_state,
    _is_today_or_latest_replay_date,
    _range_key_from_button,
)
from callbacks_paper import _add_trade_markers_to_fig


def register_watch_state_callbacks(app, context: CallbackContext):
    """The saved Watch state (symbol, replay speed, replay index, replay date)."""

    @app.callback(
        Output("watch-state", "data"),
        Input("watch-symbol-dropdown", "value"),
        Input("replay-speed", "value"),
        Input("replay-slider", "value"),
        Input("replay-date", "date"),
        State("watch-state", "data"),
        prevent_initial_call=True,
    )
    def save_watch_state(symbol, replay_speed, replay_index, replay_date, current_state):
        state = dict(current_state or {})
        if symbol:
            state["symbol"] = symbol
        if replay_speed is not None:
            state["replay_speed"] = replay_speed
        if replay_index is not None:
            state["replay_index"] = replay_index
        state["replay_date"] = replay_date
        return state



def register_watch_chart_state_callbacks(app, context: CallbackContext):
    """The Watch chart interaction state (range buttons, reset, pan/zoom)."""

    # ------------------------------------------------------------
    # Watch chart interaction state
    # ------------------------------------------------------------
    @app.callback(
        Output("watch-chart-state", "data"),
        Input("watch-live-mode", "n_clicks"),
        Input("watch-reset-view", "n_clicks"),
        Input("watch-range-1d", "n_clicks"),
        Input("watch-range-1w", "n_clicks"),
        Input("watch-range-1m", "n_clicks"),
        Input("watch-range-3m", "n_clicks"),
        Input("watch-range-1y", "n_clicks"),
        Input("watch-range-5y", "n_clicks"),
        Input("watch-range-max", "n_clicks"),
        Input("watch-chart", "relayoutData"),
        State("watch-chart-state", "data"),
        prevent_initial_call=True,
    )
    def update_watch_chart_state(*args):
        current_state = dict(args[-1] or _default_chart_state())
        relayout_data = args[-2]
        trigger_id = ctx.triggered_id

        if trigger_id in {"watch-live-mode", "watch-reset-view"}:
            return _default_chart_state(current_state.get("range_key", "1D"))

        if isinstance(trigger_id, str) and trigger_id.startswith("watch-range-"):
            range_key = _range_key_from_button(trigger_id, "watch-range-", "1D")
            return _default_chart_state(range_key)

        if trigger_id == "watch-chart":
            parsed = _clean_relayout_range(relayout_data)
            if parsed is no_update:
                return no_update

            new_state = dict(current_state)
            new_state.update(parsed)
            new_state["range_key"] = current_state.get("range_key", "1D")
            return new_state

        return no_update



def register_watch_callbacks(app, context: CallbackContext):
    """The Watch chart: candles, paper trade markers and Strategy Lab overlays."""
    replay_service = context.replay_service
    market_data_provider = context.market_data_provider
    paper_trading_service = context.paper_trading_service
    strategy_overlay_service = context.strategy_overlay_service
    bar_view_service = context.bar_view_service
    chart_viewport_service = context.chart_viewport_service
    watch_chart_renderer = context.watch_chart_renderer
    strategy_overlay_renderer = context.strategy_overlay_renderer

    # ------------------------------------------------------------
    # Watch chart render
    # ------------------------------------------------------------
    @app.callback(
        Output("watch-chart", "figure"),
        Input("replay-render-trigger", "data"),
        Input("watch-load-request", "data"),
        Input("watch-chart-state", "data"),
        Input("paper-trade-trigger", "data"),
        Input("strategy-script-store", "data"),
        Input("watch-timeframe-dropdown", "value"),
        Input("ui-interval", "n_intervals"),
        State("main-tabs", "value"),
        State("watch-symbol-dropdown", "value"),
        State("paper-price-source", "value"),
        State("replay-date", "date"),
        prevent_initial_call=True,
    )
    def render_watch_chart(
            _render_trigger,
            _load_request,
            watch_chart_state,
            _paper_trade_trigger,
            strategy_store,
            watch_timeframe,
            _ui_n,
            active_tab,
            symbol,
            price_source,
            replay_date,
    ):
        if active_tab != "watch":
            return no_update

        symbol = (symbol or DEFAULT_SYMBOL).upper().strip()
        trigger_id = ctx.triggered_id

        # Replay already drives Watch chart updates through replay-render-trigger.
        # Do not let the general UI interval cause duplicate chart redraws while
        # Watch is using replay data.
        if trigger_id == "ui-interval":
            selected_source = str(price_source or "replay").lower().strip()
            if selected_source != "live":
                return no_update

        # Paper trades should update the paper state immediately, but they
        # should not force an expensive chart redraw while replay is actively
        # playing. When paused, allow the redraw so markers appear immediately.
        if trigger_id == "paper-trade-trigger":
            selected_source = str(price_source or "replay").lower().strip()
            if selected_source != "live":
                try:
                    if bool(replay_service.info().get("playing")):
                        return no_update
                except Exception:
                    pass

        try:
            price_source = str(price_source or "replay").lower().strip()
            display_timeframe = str(watch_timeframe or "1 min")

            use_live_watch_data = (
                    price_source == "live"
                    and _is_today_or_latest_replay_date(replay_date)
            )
            try:
                replay_info_for_render = replay_service.info()
                replay_idx_for_render = max(
                    1,
                    int(replay_info_for_render.get("current_index", 1) or 1),
                )
                replay_max_idx_for_render = max(
                    1,
                    int(replay_info_for_render.get("max_index", 1) or 1),
                )
                is_replay_finished_for_render = (
                    not use_live_watch_data
                    and replay_max_idx_for_render > 1
                    and replay_idx_for_render >= replay_max_idx_for_render
                )
                is_replay_playing_for_render = (
                        not use_live_watch_data
                        and bool(replay_info_for_render.get("playing"))
                        and not is_replay_finished_for_render
                )
            except Exception:
                is_replay_playing_for_render = False
                is_replay_finished_for_render = False
                replay_idx_for_render = 1
                replay_max_idx_for_render = 1

            replay_visible_limit = (
                REPLAY_ACTIVE_RENDER_BAR_LIMIT
                if is_replay_playing_for_render
                else None
            )


            watch_view = bar_view_service.build_watch_view(
                market_data_provider=market_data_provider,
                replay_service=replay_service,
                symbol=symbol,
                display_timeframe=display_timeframe,
                use_live_watch_data=use_live_watch_data,
                replay_visible_limit=replay_visible_limit,
            )

            visible = watch_view.visible_bars
            chart_bars = watch_view.chart_bars
            current_price = watch_view.current_price

            source_label = watch_view.source
            if source_label not in {"live", "replay"}:
                source_label = "live" if use_live_watch_data else "replay"

            if watch_view.is_empty:
                message = watch_view.error or f"Loading {watch_view.chart_label} data..."
                fig = watch_chart_renderer.empty_figure(
                    f"{symbol} | {display_timeframe} | {message}"
                )
                fig.update_layout(uirevision=f"watch-{symbol}-{source_label}-empty")
                return fig

            fig = watch_chart_renderer.base_candles(
                chart_bars=chart_bars,
                symbol=symbol,
                display_timeframe=display_timeframe,
                current_price=current_price,
            )

            # Paper trade markers only belong on Watch.
            # During active replay playback, do not query fills and redraw markers on
            # every frame. Paper state still updates immediately; visual markers refresh
            # when replay is paused, stepped, reset, or otherwise redrawn.
            if paper_trading_service is not None and not is_replay_playing_for_render:
                try:
                    fills_df = paper_trading_service.fills_df()

                    if (
                            fills_df is not None
                            and not fills_df.empty
                            and "symbol" in fills_df.columns
                    ):
                        fills_df = fills_df[
                            fills_df["symbol"].astype(str).str.upper() == symbol.upper()
                            ]

                    fig = _add_trade_markers_to_fig(fig, chart_bars, fills_df)

                except Exception as exc:
                    print(f"[WATCH TRADE MARKER ERROR] {exc}", flush=True)

            # Strategy Lab overlays.
            try:
                strategy_store = strategy_store or {}
                script_text = strategy_overlay_service.script_for_symbol(
                    strategy_store,
                    symbol,
                )
                strategy_enabled = bool(script_text)

                if strategy_enabled and script_text:
                    try:
                        is_replay_playing = is_replay_playing_for_render
                    except Exception:
                        is_replay_playing = False

                    strategy_source_raw = watch_view.full_bars.copy()

                    if strategy_source_raw is None or strategy_source_raw.empty:
                        strategy_source_raw = visible.copy()

                    strategy_source_bars = bar_view_service.resample_bars(
                        strategy_source_raw,
                        display_timeframe,
                    )

                    if strategy_source_bars is not None and not strategy_source_bars.empty:
                        snapshot = strategy_overlay_service.get_or_run(
                            script=script_text,
                            bars=strategy_source_bars,
                            symbol=symbol,
                            timeframe=display_timeframe,
                            source_label=source_label,
                        )

                        if snapshot is not None:
                            strategy_result = snapshot.result
                            render_strategy_result = strategy_result

                            try:
                                if (
                                        source_label == "replay"
                                        and chart_bars is not None
                                        and not chart_bars.empty
                                ):
                                    render_strategy_result = (
                                        strategy_overlay_service.engine.filter_result_to_bars(
                                            result=strategy_result,
                                            source_bars=strategy_source_bars,
                                            target_bars=chart_bars,
                                        )
                                    )
                            except Exception as strategy_filter_exc:
                                print(
                                    f"[STRATEGY FILTER WARNING] {strategy_filter_exc}",
                                    flush=True,
                                )
                                render_strategy_result = strategy_result

                            warning_key = (
                                symbol,
                                source_label,
                                display_timeframe,
                                len(strategy_source_bars),
                                tuple(strategy_result.errors or []),
                            )

                            if (
                                    strategy_result.errors
                                    and getattr(
                                render_watch_chart,
                                "_last_strategy_warning_key",
                                None,
                            )
                                    != warning_key
                            ):
                                print(
                                    "[STRATEGY SCRIPT WARNINGS] "
                                    + " | ".join(strategy_result.errors[:12]),
                                    flush=True,
                                )
                                render_watch_chart._last_strategy_warning_key = warning_key

                            fig = strategy_overlay_renderer.add_to_figure(
                                fig=fig,
                                engine=strategy_overlay_service.engine,
                                chart_bars=chart_bars,
                                strategy_result=render_strategy_result,
                                is_replay_playing=is_replay_playing,
                                context="WATCH",
                            )


            except Exception as strategy_exc:
                print(f"[STRATEGY OVERLAY ERROR] {strategy_exc}", flush=True)

            watch_default_range = "1D"
            if callable(normalize_watch_chart_state_for_render):
                try:
                    watch_chart_state, watch_default_range = normalize_watch_chart_state_for_render(
                        watch_chart_state,
                        chart_bars,
                        display_timeframe=display_timeframe,
                        price_source=price_source,
                        trigger_id=trigger_id,
                    )
                except Exception as chart_state_exc:
                    print(f"[WATCH CHART STATE NORMALIZE WARNING] {chart_state_exc}", flush=True)
                    watch_default_range = "1D"

            fig = chart_viewport_service.apply_chart_view(
                fig,
                chart_bars,
                watch_chart_state,
                default_range=watch_default_range,
            )

            state = watch_chart_state or {}
            range_key = chart_viewport_service.safe_range_key(
                state.get("range_key"),
                "1D",
            )
            mode = state.get("mode", "live")

            strategy_key = ""
            try:
                strategy_key = str((strategy_store or {}).get("nonce", ""))
            except Exception:
                strategy_key = ""

            idx = replay_idx_for_render or watch_view.current_index

            paper_key = ""
            if not is_replay_playing_for_render:
                try:
                    paper_key = str(_paper_trade_trigger or "")
                except Exception:
                    paper_key = ""

            fig.update_layout(
                uirevision=f"watch-{symbol}-{source_label}-{display_timeframe}-{mode}-{range_key}",
                datarevision=(
                    f"watch-{symbol}-{source_label}-{display_timeframe}-{mode}-{range_key}-"
                    f"{idx}-{strategy_key}-{paper_key}-{int(is_replay_playing_for_render)}"
                ),
                dragmode="pan",
            )

            return fig

        except Exception as exc:
            print(f"[WATCH CHART RENDER ERROR] {exc}", flush=True)
            fig = watch_chart_renderer.empty_figure(f"Replay loading... {exc}")
            fig.update_layout(uirevision=f"watch-{symbol or DEFAULT_SYMBOL}-error")
            return fig

    def _resample_watch_bars(bars, timeframe):
        """
        Convert 1-minute replay/live bars into larger chart intervals for Watch.
        Replay still runs on the original data; this only changes chart display.
        """

        if bars is None or bars.empty:
            return pd.DataFrame()

        timeframe = str(timeframe or "1 min").lower().strip()

        rule_map = {
            "1 min": None,
            "1m": None,
            "5 min": "5min",
            "5m": "5min",
            "15 min": "15min",
            "15m": "15min",
            "30 min": "30min",
            "30m": "30min",
            "1 hour": "1h",
            "1h": "1h",
            "1 day": "1D",
            "1d": "1D",
        }

        rule = rule_map.get(timeframe)

        clean = bars.copy()

        if "time" not in clean.columns:
            return clean

        clean["time"] = pd.to_datetime(
            clean["time"],
            errors="coerce",
            format="mixed",
        )

        clean = clean.dropna(
            subset=["time", "open", "high", "low", "close"]
        ).copy()

        if clean.empty:
            return clean

        for col in ["open", "high", "low", "close"]:
            clean[col] = pd.to_numeric(clean[col], errors="coerce")

        if "volume" in clean.columns:
            clean["volume"] = pd.to_numeric(clean["volume"], errors="coerce").fillna(0)
        else:
            clean["volume"] = 0

        clean = clean.dropna(subset=["open", "high", "low", "close"]).copy()
        clean = clean.sort_values("time").copy()

        if rule is None:
            return clean.reset_index(drop=True)

        resampled = (
            clean.set_index("time")
            .resample(rule)
            .agg(
                {
                    "open": "first",
                    "high": "max",
                    "low": "min",
                    "close": "last",
                    "volume": "sum",
                }
            )
            .dropna(subset=["open", "high", "low", "close"])
            .reset_index()
        )

        return resampled.reset_index(drop=True)



def register_watch_metrics_callbacks(app, context: CallbackContext):
    """The Watch metrics strip and stats grid, and the bar snapshots they read."""
    rt = context.rt
    replay_service = context.replay_service
    market_data_provider = context.market_data_provider
    bar_view_service = context.bar_view_service

    # ------------------------------------------------------------
    # Watch metrics render
    # ------------------------------------------------------------
    @app.callback(
        Output("watch-metrics-strip", "children"),
        Input("replay-render-trigger", "data"),
        Input("watch-load-request", "data"),
        Input("watch-timeframe-dropdown", "value"),
        Input("ui-interval", "n_intervals"),
        State("main-tabs", "value"),
        State("watch-symbol-dropdown", "value"),
        State("paper-price-source", "value"),
        State("replay-date", "date"),
        prevent_initial_call=True,
    )
    def render_watch_metrics_strip(
            _render_trigger,
            _load_request,
            _watch_timeframe,
            _ui_n,
            active_tab,
            symbol,
            price_source,
            replay_date,
    ):
        # The interval is a redraw trigger only (bd ReEquity-tp1). The strip
        # shows the last price, the change since the session open and the time
        # of the latest bar; resampling keeps the first open and last close, and
        # would only move "Updated" back to the start of the last bucket.
        if active_tab != "watch":
            return no_update

        symbol = (symbol or DEFAULT_SYMBOL).upper().strip()
        trigger_id = ctx.triggered_id

        try:
            price_source = str(price_source or "replay").lower().strip()

            use_live_watch_data = (
                    price_source == "live"
                    and _is_today_or_latest_replay_date(replay_date)
            )

            if trigger_id == "ui-interval" and not use_live_watch_data:
                return no_update

            current_price, open_val, updated_at = _watch_metrics_snapshot(
                symbol=symbol,
                price_source=price_source,
                replay_date=replay_date,
                replay_visible_limit=(
                    REPLAY_ACTIVE_RENDER_BAR_LIMIT
                    if not use_live_watch_data
                    else None
                ),
            )
            company = rt.get_company_name(symbol)

            return _build_watch_metrics_strip(
                symbol,
                company,
                current_price,
                open_val,
                updated_at,
            )

        except Exception as exc:
            print(f"[WATCH METRICS STRIP ERROR] {exc}", flush=True)
            return []

    # ------------------------------------------------------------
    # Watch stats render
    # ------------------------------------------------------------
    @app.callback(
        Output("watch-stats-grid", "children"),
        Input("replay-render-trigger", "data"),
        Input("watch-load-request", "data"),
        Input("watch-timeframe-dropdown", "value"),
        Input("ui-interval", "n_intervals"),
        State("main-tabs", "value"),
        State("watch-symbol-dropdown", "value"),
        State("paper-price-source", "value"),
        State("replay-date", "date"),
        prevent_initial_call=True,
    )
    def render_watch_stats_grid(
            _render_trigger,
            _load_request,
            watch_timeframe,
            _ui_n,
            active_tab,
            symbol,
            price_source,
            replay_date,
    ):
        if active_tab != "watch":
            return no_update

        symbol = (symbol or DEFAULT_SYMBOL).upper().strip()
        trigger_id = ctx.triggered_id

        try:
            price_source = str(price_source or "replay").lower().strip()
            display_timeframe = str(watch_timeframe or "1 min")

            use_live_watch_data = (
                    price_source == "live"
                    and _is_today_or_latest_replay_date(replay_date)
            )

            if trigger_id == "ui-interval" and not use_live_watch_data:
                return no_update

            stats_bars = _watch_stats_bars(
                symbol=symbol,
                price_source=price_source,
                replay_date=replay_date,
                display_timeframe=display_timeframe,
                replay_visible_limit=(
                    REPLAY_ACTIVE_RENDER_BAR_LIMIT
                    if not use_live_watch_data
                    else None
                ),
            )

            if stats_bars is None or stats_bars.empty:
                return []

            return _build_stats_grid_from_bars(stats_bars)

        except Exception as exc:
            print(f"[WATCH STATS GRID ERROR] {exc}", flush=True)
            return []

    def _watch_metrics_snapshot(
            symbol: str,
            price_source: str,
            replay_date,
            replay_visible_limit: int | None = None,
    ) -> tuple[float | None, float | None, datetime]:
        symbol = (symbol or DEFAULT_SYMBOL).upper().strip()
        source = str(price_source or "replay").lower().strip()

        use_live_watch_data = (
                source == "live"
                and _is_today_or_latest_replay_date(replay_date)
        )

        if use_live_watch_data:
            try:
                market_data_provider.request_symbol(symbol)
            except Exception:
                pass

            snap = market_data_provider.get_snapshot(symbol, "1 min")
            bars = bar_view_service.clean_bars(getattr(snap, "bars", None))

            current_price = getattr(snap, "last", None)
            if current_price is None and not bars.empty:
                current_price = float(bars.iloc[-1]["close"])

            open_val = float(bars.iloc[0]["open"]) if not bars.empty else None
            updated_at = getattr(snap, "updated_at", None) or datetime.now()

            return (
                float(current_price) if current_price is not None else None,
                open_val,
                updated_at,
            )

        visible = bar_view_service.clean_bars(
            replay_service.visible_bars(limit=replay_visible_limit)
        )
        visible = _slice_replay_bars_to_active_session(visible)

        if visible.empty:
            return None, None, datetime.now()

        current_bar = visible.iloc[-1]
        current_price = float(current_bar["close"])
        open_val = float(visible.iloc[0]["open"])
        updated_at = pd.to_datetime(
            current_bar.get("time", datetime.now()),
            errors="coerce",
            format="mixed",
        )

        if pd.isna(updated_at):
            updated_at = datetime.now()
        else:
            updated_at = updated_at.to_pydatetime()

        return current_price, open_val, updated_at

    def _slice_replay_bars_to_active_session(
            bars: pd.DataFrame | None,
    ) -> pd.DataFrame:
        visible = bar_view_service.clean_bars(bars)
        if visible.empty or "time" not in visible.columns:
            return visible

        try:
            times = pd.to_datetime(visible["time"], errors="coerce", format="mixed")
            if times.empty:
                return visible

            session_day = times.iloc[-1]
            if pd.isna(session_day):
                return visible

            session_mask = times.dt.normalize() == session_day.normalize()
            session_bars = visible.loc[session_mask].copy()
            if not session_bars.empty:
                return session_bars.reset_index(drop=True)
        except Exception:
            pass

        return visible.reset_index(drop=True)

    def _watch_stats_bars(
            symbol: str,
            price_source: str,
            replay_date,
            display_timeframe: str,
            replay_visible_limit: int | None = None,
    ) -> pd.DataFrame:
        symbol = (symbol or DEFAULT_SYMBOL).upper().strip()
        source = str(price_source or "replay").lower().strip()

        use_live_watch_data = (
                source == "live"
                and _is_today_or_latest_replay_date(replay_date)
        )

        if use_live_watch_data:
            try:
                market_data_provider.request_symbol(symbol)
            except Exception:
                pass

            snap = market_data_provider.get_snapshot(symbol, "1 min")
            live_bars = bar_view_service.clean_bars(getattr(snap, "bars", None))
            return bar_view_service.resample_bars(live_bars, display_timeframe)

        visible = bar_view_service.clean_bars(
            replay_service.visible_bars(limit=replay_visible_limit)
        )
        visible = _slice_replay_bars_to_active_session(visible)
        return bar_view_service.resample_bars(visible, display_timeframe)



# ------------------------------------------------------------------
# Historical snippets kept for reference during the performance refactor.
# ------------------------------------------------------------------
# REPLAY_ACTIVE_RENDER_BAR_LIMIT = None
# REPLAY_ACTIVE_METRICS_UPDATE_EVERY = 1
#
# watch_view = bar_view_service.build_watch_view(
#     market_data_provider=market_data_provider,
#     replay_service=replay_service,
#     symbol=symbol,
#     display_timeframe=display_timeframe,
#     use_live_watch_data=use_live_watch_data,
# )
#
# return _build_watch_metrics_strip(
#     symbol,
#     company,
#     current_price,
#     open_val,
#     updated_at,
#     details=details,
# )
#
# stats = _build_stats_grid_from_bars(watch_view.chart_bars)
# return metrics, stats
#
# visible = bar_view_service.clean_bars(
#     replay_service.visible_bars(limit=replay_visible_limit)
# )
# open_val = float(visible.iloc[0]["open"]) if not visible.empty else None
#
# return [
#     html.Div(
#         className="stat-card",
#         children=[
#             html.Div(className="stat-row", children=[html.Div("Open", className="stat-label"), html.Div(f"{open_v:,.2f}", className="stat-value")]),
#             html.Div(className="stat-row", children=[html.Div("High", className="stat-label"), html.Div(f"{high_v:,.2f}", className="stat-value")]),
#             html.Div(className="stat-row", children=[html.Div("Low", className="stat-label"), html.Div(f"{low_v:,.2f}", className="stat-value")]),
#         ],
#     ),
#     html.Div(
#         className="stat-card",
#         children=[
#             html.Div(className="stat-row", children=[html.Div("Close", className="stat-label"), html.Div(f"{close_v:,.2f}", className="stat-value")]),
#             html.Div(className="stat-row", children=[html.Div("Bars", className="stat-label"), html.Div(f"{len(df):,}", className="stat-value")]),
#             html.Div(className="stat-row", children=[html.Div("Volume", className="stat-label"), html.Div(f"{volume_v:,.0f}", className="stat-value")]),
#         ],
#     ),
#     html.Div(
#         className="stat-card",
#         children=[
#             html.Div(className="stat-row", children=[html.Div("Range", className="stat-label"), html.Div(f"{high_v - low_v:,.2f}", className="stat-value")]),
#             html.Div(className="stat-row", children=[html.Div("First Bar", className="stat-label"), html.Div(str(first["time"])[:16], className="stat-value")]),
#             html.Div(className="stat-row", children=[html.Div("Last Bar", className="stat-label"), html.Div(str(last["time"])[:16], className="stat-value")]),
#         ],
#     ),
# ]
