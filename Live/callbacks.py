# =============================================================================
# CALLBACK ORDER WARNING
# =============================================================================
# This app is sensitive to callback order because several callbacks share
# interval/store-trigger dependencies.
#
# Keep callback order stable. Render callbacks should not mutate replay/paper/live
# service state except for safe snapshot reads. State mutation should happen in
# control callbacks, then trigger render callbacks through dcc.Store values.
# =============================================================================
from __future__ import annotations

from datetime import datetime
import time



import pandas as pd
from dash import Input, Output, State, html, no_update, ctx

from config import DEFAULT_SYMBOL, DEFAULT_TIMEFRAME
from utils.chart_utils import create_candlestick_figure
from core.StrategyEngine import StrategyEngine
from core.BackTestEngine import BackTestEngine

from services.strategy_overlay_service import StrategyOverlayService
from services.bar_view_service import BarViewService
from services.chart_viewport_service import ChartViewportService

try:
    from services.watch_chart_state import normalize_watch_chart_state_for_render
except Exception:
    normalize_watch_chart_state_for_render = None

from renderers.watch_chart_renderer import WatchChartRenderer
from renderers.strategy_overlay_renderer import StrategyOverlayRenderer

from callbacks_common import (
    CallbackContext,
    REPLAY_ACTIVE_RENDER_BAR_LIMIT,
    WATCH_UI_REFRESH_MIN_SECONDS,
    _apply_chart_view,
    _build_metrics_strip,
    _build_stats_grid_from_bars,
    _build_watch_metrics_strip,
    _clean_relayout_range,
    _default_chart_state,
    _empty_figure,
    _is_today_or_latest_replay_date,
    _range_key_from_button,
    _replay_background_range_jobs_enabled,
    _replay_job_cancel_pending_view,
    _replay_job_display_percent,
    _replay_job_progress_children,
    _replay_job_snapshot_to_store,
    _safe_range_key,
)
from callbacks_paper import _add_trade_markers_to_fig, register_paper_callbacks
from callbacks_strategy import register_strategy_callbacks, register_strategy_script_store_callbacks


def register_callbacks(
        app,
        rt,
        replay_service,
        symbol_options,
        timeframe_map,
        paper_trading_service=None,
        paper_state_cache=None,
        market_data_provider=None,
):
    strategy_engine = StrategyEngine()
    strategy_overlay_service = StrategyOverlayService()
    bar_view_service = BarViewService()
    chart_viewport_service = ChartViewportService()
    watch_chart_renderer = WatchChartRenderer()
    strategy_overlay_renderer = StrategyOverlayRenderer(
        replay_max_bars=160,
        replay_max_signals=25,
        slow_log_ms=120,
    )
    backtest_engine = BackTestEngine()

    # Keep this patch backward-compatible. During the transition, callbacks may
    # still receive the raw RealTimeIB object as rt, while replay/live bar paths
    # move through MarketDataProvider.
    if market_data_provider is None:
        market_data_provider = rt

    # Shared by the paper and strategy surfaces, so it reaches them through
    # the CallbackContext rather than living in either module.
    def _paper_current_price_and_time(
            symbol: str,
            source: str = "replay",
            replay_date=None,
    ):
        symbol = (symbol or DEFAULT_SYMBOL).upper().strip()
        source = str(source or "replay").lower().strip()

        if source == "replay":
            try:
                bar = replay_service.current_bar()
                if bar is not None:
                    return float(bar["close"]), bar.get("time", datetime.now()), "Replay Cursor"
            except Exception:
                pass

            return None, datetime.now(), "Replay Cursor"

        if source == "live":
            if not _is_today_or_latest_replay_date(replay_date):
                return (
                    None,
                    datetime.now(),
                    "Live Market unavailable for historical dates",
                )

            try:
                rt.request_symbol(symbol)
            except Exception:
                pass

            snap = rt.get_snapshot(symbol, "1 min")

            if snap.last is None:
                return None, snap.updated_at or datetime.now(), "Live Market"

            return float(snap.last), snap.updated_at or datetime.now(), "Live Market"

        return None, datetime.now(), source

    context = CallbackContext(
        rt=rt,
        replay_service=replay_service,
        symbol_options=symbol_options,
        timeframe_map=timeframe_map,
        paper_trading_service=paper_trading_service,
        paper_state_cache=paper_state_cache,
        market_data_provider=market_data_provider,
        strategy_engine=strategy_engine,
        strategy_overlay_service=strategy_overlay_service,
        bar_view_service=bar_view_service,
        chart_viewport_service=chart_viewport_service,
        watch_chart_renderer=watch_chart_renderer,
        strategy_overlay_renderer=strategy_overlay_renderer,
        backtest_engine=backtest_engine,
        paper_current_price_and_time=_paper_current_price_and_time,
    )

    # Strategy overlays are cached by StrategyOverlayService.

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

    def _trading_days_between(start_date, end_date):
        start = pd.to_datetime(start_date, errors="coerce")
        end = pd.to_datetime(end_date, errors="coerce")

        if pd.isna(start) or pd.isna(end):
            return []

        if end < start:
            start, end = end, start

        days = []
        current = start.normalize()

        while current <= end.normalize():
            if int(current.weekday()) < 5:
                days.append(current.date().isoformat())

            current = current + pd.Timedelta(days=1)

        return days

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

    # ------------------------------------------------------------
    # Watch replay loading/control/clock
    # ------------------------------------------------------------
    app.clientside_callback(
        """
        function(activeTab, symbol, replayDate, loadRangeClicks, replayEndDate, timeframe, currentRequest) {
            if (activeTab !== "watch") {
                return [
                    dash_clientside.no_update,
                    dash_clientside.no_update
                ];
            }

            const ctx = dash_clientside.callback_context;
            let trigger = null;

            if (ctx && ctx.triggered && ctx.triggered.length > 0) {
                trigger = ctx.triggered[0].prop_id.split(".")[0];
            }

            // The interval dropdown is intentionally a State, not an Input.
            // Changing interval should redraw/resample the chart, not reload IB data.
            const req = currentRequest || {};
            const nonce = (req.nonce || 0) + 1;
            const mode = trigger === "replay-load-range" ? "range" : "single";

            return [
                "watch-loading-overlay",
                {
                    nonce: nonce,
                    symbol: symbol || "MSFT",
                    replay_date: replayDate || null,
                    replay_end_date: replayEndDate || replayDate || null,
                    timeframe: timeframe || "1 min",
                    load_mode: mode
                }
            ];
        }
        """,
        Output("watch-loading-overlay", "className", allow_duplicate=True),
        Output("watch-load-request", "data", allow_duplicate=True),
        Input("main-tabs", "value"),
        Input("watch-symbol-dropdown", "value"),
        Input("replay-date", "date"),
        Input("replay-load-range", "n_clicks"),
        State("replay-end-date", "date"),
        State("watch-timeframe-dropdown", "value"),
        State("watch-load-request", "data"),
        prevent_initial_call=True,
    )

    # ------------------------------------------------------------------
    # WATCH REPLAY SERVER LOADER - SINGLE DAY + STITCHED DATE RANGE
    # ------------------------------------------------------------------
    # Replace your current load_watch_symbol_from_request callback with this
    # version. Its outputs match the 5-output callback you pasted.


    @app.callback(
        Output("watch-status", "children", allow_duplicate=True),
        Output("replay-slider", "max", allow_duplicate=True),
        Output("replay-slider", "value", allow_duplicate=True),
        Output("watch-loading-overlay", "className", allow_duplicate=True),
        Output("replay-render-trigger", "data", allow_duplicate=True),
        Output("replay-range-job-store", "data", allow_duplicate=True),
        Input("watch-load-request", "data"),
        State("replay-speed", "value"),
        State("main-tabs", "value"),
        State("replay-render-trigger", "data"),
        prevent_initial_call=True,
    )
    def load_watch_symbol_from_request(load_request, replay_speed, active_tab, render_trigger):
        if active_tab != "watch":
            return no_update, no_update, no_update, no_update, no_update, no_update

        if not load_request:
            return no_update, no_update, no_update, no_update, no_update, no_update

        symbol = (load_request.get("symbol") or DEFAULT_SYMBOL).upper().strip()
        replay_date = load_request.get("replay_date")
        replay_end_date = load_request.get("replay_end_date") or replay_date

        try:
            from services.replay.timeframe_routing import normalize_replay_timeframe

            display_timeframe = normalize_replay_timeframe(load_request.get("timeframe") or "1 min")
        except Exception:
            display_timeframe = str(load_request.get("timeframe") or "1 min").strip() or "1 min"

        load_mode = load_request.get("load_mode") or "single"

        try:
            print(
                f"[WATCH LOAD REQUEST] symbol={symbol} timeframe={display_timeframe} "
                f"load_mode={load_mode} start={replay_date} end={replay_end_date}",
                flush=True,
            )
        except Exception:
            pass

        if str(load_mode or "").lower().strip() == "range":
            replay_range_decision = None
            try:
                from services.replay.range_safety import (
                    format_replay_range_decision,
                    validate_interactive_replay_range,
                )

                replay_range_decision = validate_interactive_replay_range(
                    symbol=symbol,
                    timeframe=display_timeframe,
                    start_date=replay_date,
                    end_date=replay_end_date,
                    load_mode=load_mode,
                )
            except Exception as guard_exc:
                print(f"[REPLAY RANGE GUARD ERROR] {guard_exc}", flush=True)
                replay_range_decision = None

            if replay_range_decision is not None:
                print(f"[REPLAY RANGE GUARD] {replay_range_decision.message}", flush=True)

            if replay_range_decision is not None and not replay_range_decision.allowed:
                return (
                    format_replay_range_decision(replay_range_decision),
                    no_update,
                    no_update,
                    "watch-loading-overlay hidden",
                    render_trigger or 0,
                    None,
                )

        try:
            if load_mode == "range":
                trading_days = _trading_days_between(replay_date, replay_end_date)

                if not trading_days:
                    render_trigger = int(render_trigger or 0) + 1
                    return (
                        "No weekday trading days found in selected replay range.",
                        100,
                        1,
                        "watch-loading-overlay hidden",
                        render_trigger,
                        None,
                    )

                if _replay_background_range_jobs_enabled():
                    try:
                        from services.replay.range_job_manager import get_replay_range_job_manager

                        manager = get_replay_range_job_manager()
                        active_jobs = manager.active_jobs()
                        if active_jobs:
                            snapshot = active_jobs[0]
                            store = _replay_job_snapshot_to_store(snapshot)
                            active_req = snapshot.request
                            percent = _replay_job_display_percent(snapshot)
                            percent_text = "" if percent is None else f" · {percent:.0f}%"
                            print(
                                f"[REPLAY RANGE JOB ACTIVE] job_id={snapshot.job_id} "
                                f"symbol={active_req.symbol} timeframe={active_req.timeframe} "
                                f"start={active_req.start_date} end={active_req.end_date}",
                                flush=True,
                            )
                            return (
                                (
                                    f"Replay range job already running for {active_req.symbol} "
                                    f"{active_req.start_date} -> {active_req.end_date} "
                                    f"({active_req.timeframe}){percent_text}."
                                ),
                                no_update,
                                no_update,
                                "watch-loading-overlay",
                                render_trigger or 0,
                                store,
                            )

                        snapshot = manager.start_for_replay_service(
                            replay_service=replay_service,
                            symbol=symbol,
                            timeframe=display_timeframe,
                            start_date=replay_date,
                            end_date=replay_end_date,
                            speed=replay_speed or 1,
                            force_refresh=False,
                            metadata={
                                "source": "watch",
                                "trading_days": len(trading_days),
                            },
                        )
                        store = _replay_job_snapshot_to_store(snapshot)
                        print(
                            f"[REPLAY RANGE JOB STARTED] job_id={snapshot.job_id} "
                            f"symbol={symbol} timeframe={display_timeframe} "
                            f"start={replay_date} end={replay_end_date}",
                            flush=True,
                        )
                        return (
                            (
                                f"Started background replay range load for {symbol} "
                                f"{replay_date} → {replay_end_date} · "
                                f"{len(trading_days)} trading day(s) · {display_timeframe}."
                            ),
                            no_update,
                            no_update,
                            "watch-loading-overlay",
                            render_trigger or 0,
                            store,
                        )
                    except Exception as job_exc:
                        print(f"[REPLAY RANGE JOB START ERROR] {job_exc}", flush=True)
                        return (
                            f"Could not start background replay range job: {job_exc}",
                            no_update,
                            no_update,
                            "watch-loading-overlay hidden",
                            render_trigger or 0,
                            None,
                        )

                stitched = replay_service.load_date_range(
                    symbol=symbol,
                    start_date=replay_date,
                    end_date=replay_end_date,
                    timeframe=display_timeframe,
                    speed=replay_speed or 1,
                )

                info = replay_service.info()
                max_idx = max(1, int(info.get("max_index", len(stitched))))
                idx = max(1, int(info.get("current_index", 1)))
                render_trigger = int(render_trigger or 0) + 1

                return (
                    (
                        f"Loaded {symbol} replay range {replay_date} → {replay_end_date} · "
                        f"{len(trading_days)} trading day(s) · {len(stitched):,} bars · "
                        f"display {display_timeframe}."
                    ),
                    max_idx,
                    idx,
                    "watch-loading-overlay hidden",
                    render_trigger,
                    None,
                )

            status, info = replay_service.load_replay(
                symbol=symbol,
                timeframe=display_timeframe,
                replay_date=replay_date,
                speed=replay_speed or 1,
            )

            max_idx = max(1, int(info.get("max_index", 1)))
            idx = max(1, int(info.get("current_index", 1)))
            render_trigger = int(render_trigger or 0) + 1

            return (
                f"{status} · display {display_timeframe}",
                max_idx,
                idx,
                "watch-loading-overlay hidden",
                render_trigger,
                None,
            )

        except Exception as exc:
            print(f"[REPLAY LOAD ERROR] {exc}", flush=True)
            render_trigger = int(render_trigger or 0) + 1

            return (
                f"Replay load error: {exc}",
                100,
                1,
                "watch-loading-overlay hidden",
                render_trigger,
                None,
            )


    @app.callback(
        Output("watch-status", "children", allow_duplicate=True),
        Output("watch-loading-overlay", "className", allow_duplicate=True),
        Output("replay-slider", "max", allow_duplicate=True),
        Output("replay-slider", "value", allow_duplicate=True),
        Output("replay-render-trigger", "data", allow_duplicate=True),
        Output("replay-range-job-store", "data", allow_duplicate=True),
        Output("replay-range-progress", "children"),
        Output("replay-range-cancel", "disabled"),
        Input("ui-interval", "n_intervals"),
        Input("replay-range-cancel", "n_clicks"),
        State("replay-range-job-store", "data"),
        State("main-tabs", "value"),
        State("replay-render-trigger", "data"),
        prevent_initial_call=True,
    )
    def poll_replay_range_job(_ui_n, _cancel_clicks, job_store, active_tab, render_trigger):
        if active_tab != "watch":
            return (
                no_update,
                no_update,
                no_update,
                no_update,
                no_update,
                no_update,
                no_update,
                no_update,
            )

        # The handle may be missing even though a job is running: the tab was
        # closed or reloaded mid-load and the worker thread kept going. The
        # manager is asked what to follow, so a reopened tab reattaches to the
        # running job instead of leaving it orphaned with its slot held
        # (bd ReEquity-guc).
        held = job_store if isinstance(job_store, dict) else {}
        job_id = str(held.get("job_id") or "").strip()

        try:
            from services.replay.range_job_manager import get_replay_range_job_manager

            manager = get_replay_range_job_manager()
        except Exception as exc:
            if not held:
                return (
                    no_update,
                    no_update,
                    no_update,
                    no_update,
                    no_update,
                    no_update,
                    "",
                    True,
                )
            return (
                f"Replay range job manager unavailable: {exc}",
                "watch-loading-overlay hidden",
                no_update,
                no_update,
                no_update,
                None,
                "",
                True,
            )

        try:
            if ctx.triggered_id == "replay-range-cancel" and job_id:
                snapshot = manager.cancel(job_id)
            else:
                snapshot = manager.job_to_follow(job_id)
        except Exception as exc:
            return (
                f"Replay range job error: {exc}",
                "watch-loading-overlay hidden",
                no_update,
                no_update,
                no_update,
                None,
                "",
                True,
            )

        if snapshot is None:
            if not held:
                # Nothing held and nothing running: the idle state.
                return (
                    no_update,
                    no_update,
                    no_update,
                    no_update,
                    no_update,
                    no_update,
                    "",
                    True,
                )
            return (
                "Replay range job was not found." if job_id else no_update,
                "watch-loading-overlay hidden",
                no_update,
                no_update,
                no_update,
                None,
                "",
                True,
            )

        progress_children = _replay_job_progress_children(snapshot)
        store = _replay_job_snapshot_to_store(snapshot)

        if snapshot.status == "running" and getattr(snapshot, "cancel_requested", False):
            label, cancel_disabled = _replay_job_cancel_pending_view(snapshot)
            return (
                label,
                "watch-loading-overlay",
                no_update,
                no_update,
                no_update,
                store,
                progress_children,
                cancel_disabled,
            )

        if snapshot.status in {"queued", "running"}:
            percent = _replay_job_display_percent(snapshot)
            label = "Replay range loading"
            if percent is not None:
                label += f": {percent:.0f}%"
            return (
                f"{label} · {snapshot.message}",
                "watch-loading-overlay",
                no_update,
                no_update,
                no_update,
                store,
                progress_children,
                False,
            )

        if snapshot.status == "succeeded":
            info = replay_service.info()
            max_idx = max(1, int(info.get("max_index", 1) or 1))
            idx = max(1, int(info.get("current_index", 1) or 1))
            render_trigger = int(render_trigger or 0) + 1

            summary = snapshot.result_summary or {}
            rows = summary.get("rows")
            try:
                rows_text = f"{int(rows):,} bars"
            except Exception:
                rows_text = f"{rows} bars" if rows is not None else "bars loaded"

            req = snapshot.request
            message = (
                f"Loaded {req.symbol} replay range {req.start_date} → {req.end_date} · "
                f"{rows_text} · {req.timeframe}."
            )

            try:
                manager.cleanup_finished(max_age_seconds=0)
            except Exception:
                pass

            return (
                message,
                "watch-loading-overlay hidden",
                max_idx,
                idx,
                render_trigger,
                None,
                progress_children,
                True,
            )

        if snapshot.status == "cancelled":
            try:
                manager.cleanup_finished(max_age_seconds=0)
            except Exception:
                pass

            return (
                "Replay range load cancelled.",
                "watch-loading-overlay hidden",
                no_update,
                no_update,
                no_update,
                None,
                progress_children,
                True,
            )

        if snapshot.done:
            # Every other terminal status -- failed, timed_out -- ends here.
            # Matching only "failed" left a timed-out job polled forever with
            # its handle kept and the cancel button live.
            try:
                manager.cleanup_finished(max_age_seconds=0)
            except Exception:
                pass

            outcome = "timed out" if snapshot.status == "timed_out" else "failed"
            return (
                f"Replay range load {outcome}: {snapshot.error or snapshot.message}",
                "watch-loading-overlay hidden",
                no_update,
                no_update,
                no_update,
                None,
                progress_children,
                True,
            )

        # Unreachable while JobStatus is queued/running plus TERMINAL_STATUSES;
        # kept so an unknown status keeps polling instead of raising.
        return (
            f"Replay range job status: {snapshot.status}",
            no_update,
            no_update,
            no_update,
            no_update,
            store,
            progress_children,
            False,
        )
    @app.callback(
        Output("watch-status", "children", allow_duplicate=True),
        Input("replay-speed", "value"),
        State("main-tabs", "value"),
        prevent_initial_call=True,
    )
    def update_replay_speed(speed, active_tab):
        if active_tab != "watch":
            return no_update

        try:
            replay_service.set_speed(speed or 1)
            return f"Replay speed set to {speed or 1}x"
        except Exception as exc:
            return f"Replay speed error: {exc}"

    @app.callback(
        Output("watch-status", "children", allow_duplicate=True),
        Output("replay-render-trigger", "data", allow_duplicate=True),
        Input("replay-play", "n_clicks"),
        Input("replay-pause", "n_clicks"),
        Input("replay-step", "n_clicks"),
        Input("replay-rewind", "n_clicks"),
        State("replay-render-trigger", "data"),
        State("main-tabs", "value"),
        prevent_initial_call=True,
    )
    def control_replay(
            play_clicks,
            pause_clicks,
            step_clicks,
            rewind_clicks,
            render_trigger,
            active_tab,
    ):
        if active_tab != "watch":
            return no_update, no_update

        trigger = ctx.triggered_id
        render_trigger = int(render_trigger or 0)

        try:
            info = replay_service.info()
            max_index = max(1, int(info.get("max_index", 1)))

            if max_index <= 1:
                return "No replay data loaded.", no_update

            if trigger == "replay-play":
                replay_service.play()
                return "Replay playing", render_trigger + 1

            if trigger == "replay-pause":
                replay_service.pause()
                return "Replay paused", render_trigger + 1

            if trigger == "replay-step":
                replay_service.forward(1)
                idx = max(1, int(replay_service.info().get("current_index", 1)))
                return f"Replay stepped to {idx}", render_trigger + 1

            if trigger == "replay-rewind":
                replay_service.rewind(1)
                idx = max(1, int(replay_service.info().get("current_index", 1)))
                return f"Replay rewound to {idx}", render_trigger + 1

                # Ignore programmatic slider updates from render_watch_tab.
                # Only treat it as user input when the value actually changes.
                if idx == current_idx:
                    return no_update, no_update

                replay_service.set_index(idx)
                return f"Replay moved to {idx}", render_trigger + 1

            return no_update, no_update

        except Exception as exc:
            print(f"[REPLAY CONTROL ERROR] {exc}", flush=True)
            return f"Replay control error: {exc}", no_update

    @app.callback(
        Output("watch-status", "children", allow_duplicate=True),
        Output("replay-render-trigger", "data", allow_duplicate=True),
        Input("replay-slider", "value"),
        State("replay-render-trigger", "data"),
        State("main-tabs", "value"),
        prevent_initial_call=True,
    )
    def seek_replay_from_slider(slider_value, render_trigger, active_tab):
        """
        Manual replay seek.

        Moving the slider should immediately move the replay cursor and redraw the
        chart, even while replay is paused. This keeps user control separate from
        Play/Pause/Step button logic.
        """
        if active_tab != "watch":
            return no_update, no_update

        if slider_value is None:
            return no_update, no_update

        try:
            info = replay_service.info()
            max_index = max(1, int(info.get("max_index", 1) or 1))
            current_idx = max(1, int(info.get("current_index", 1) or 1))

            idx = max(1, min(int(slider_value or 1), max_index))

            if idx == current_idx:
                return no_update, no_update

            # Manual slider movement should give the user control.
            # Pause playback so the clock does not immediately fight the seek.
            try:
                replay_service.pause()
            except Exception:
                pass

            replay_service.set_index(idx)

            return (
                f"Replay moved to {idx:,} / {max_index:,}",
                int(render_trigger or 0) + 1,
            )

        except Exception as exc:
            print(f"[REPLAY SLIDER SEEK ERROR] {exc}", flush=True)
            return f"Replay slider error: {exc}", no_update
        
    @app.callback(
        Output("replay-render-trigger", "data", allow_duplicate=True),
        Input("replay-clock", "n_intervals"),
        State("replay-render-trigger", "data"),
        State("main-tabs", "value"),
        prevent_initial_call=True,
    )
    def advance_replay_clock(_n, render_trigger, active_tab):
        if active_tab != "watch":
            return no_update

        try:
            info_before = replay_service.info()

            if not info_before.get("playing"):
                return no_update

            before_idx = max(1, int(info_before.get("current_index", 1) or 1))
            before_max_idx = max(1, int(info_before.get("max_index", 1) or 1))

            replay_service.tick()

            info_after = replay_service.info()
            after_idx = max(1, int(info_after.get("current_index", 1) or 1))
            after_max_idx = max(1, int(info_after.get("max_index", before_max_idx) or before_max_idx))

            if after_idx >= after_max_idx:
                try:
                    replay_service.pause()
                except Exception:
                    pass
                return int(render_trigger or 0) + 1

            playing_before = bool(info_before.get("playing"))
            playing_after = bool(info_after.get("playing"))

            if after_idx != before_idx or playing_before != playing_after:
                return int(render_trigger or 0) + 1

            return no_update

        except Exception as exc:
            print(f"[REPLAY CLOCK ERROR] {exc}", flush=True)
            return no_update

    @app.callback(
        Output("watch-ui-refresh-trigger", "data"),
        Input("replay-render-trigger", "data"),
        Input("watch-load-request", "data"),
        State("watch-ui-refresh-trigger", "data"),
        State("main-tabs", "value"),
        prevent_initial_call=True,
    )
    def buffer_watch_ui_refresh(_replay_trigger, _load_request, current_value, active_tab):
        if active_tab != "watch":
            return no_update

        trigger_id = ctx.triggered_id
        next_value = int(current_value or 0) + 1

        if trigger_id == "watch-load-request":
            buffer_watch_ui_refresh._last_emit_at = time.perf_counter()
            return next_value

        try:
            replay_info = replay_service.info()
            replay_playing = bool(replay_info.get("playing"))
            replay_idx = max(1, int(replay_info.get("current_index", 1) or 1))
            replay_max_idx = max(1, int(replay_info.get("max_index", 1) or 1))
        except Exception:
            replay_playing = False
            replay_idx = 1
            replay_max_idx = 1

        if not replay_playing or replay_idx >= replay_max_idx:
            buffer_watch_ui_refresh._last_emit_at = time.perf_counter()
            return next_value

        now = time.perf_counter()
        last_emit_at = float(getattr(buffer_watch_ui_refresh, "_last_emit_at", 0.0) or 0.0)

        if last_emit_at <= 0.0 or (now - last_emit_at) >= WATCH_UI_REFRESH_MIN_SECONDS:
            buffer_watch_ui_refresh._last_emit_at = now
            return next_value

        return no_update

    register_strategy_callbacks(app, context)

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
            try:
                snap = rt.get_snapshot(symbol, timeframe)
            except Exception as snapshot_exc:
                msg = str(snapshot_exc)

                if "No loaded state" in msg:
                    try:
                        rt.request_symbol(symbol)
                    except Exception:
                        pass

                    fig = _empty_figure(f"{symbol} | Loading live candles...")
                    quote_text = f"LIVE · {company_name} ({symbol}) · Loading live data..."

                    metrics = [
                        html.Div(f"{symbol} / {company_name}", className="metric-price"),
                        html.Div("Waiting for live candles...", className="metric-muted"),
                    ]

                    stats = [
                        html.Div(
                            className="stat-card",
                            children=[
                                html.Div("Waiting for bars...", className="stat-label")
                            ],
                        )
                    ]

                    return quote_text, fig, metrics, stats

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
                fig = _empty_figure(f"{symbol} | Waiting for live candles...")
                quote_text = f"LIVE · {company_name} ({symbol}) · Waiting for candles"
                return quote_text, fig, [], []

            latest_time = str(bars.iloc[-1]["time"])
            latest_open = float(bars.iloc[-1]["open"])
            latest_high = float(bars.iloc[-1]["high"])
            latest_low = float(bars.iloc[-1]["low"])
            latest_close = float(bars.iloc[-1]["close"])
            current_price = float(snap.last) if snap.last is not None else latest_close

            state = dashboard_chart_state or {}
            range_key = _safe_range_key(state.get("range_key"), "1D")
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
                    f"LIVE · {company_name} ({symbol}) · Updated {updated} · "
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
                f"LIVE · {company_name} ({symbol}) · Updated {updated} · "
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
            fig = _empty_figure(f"Loading dashboard... {exc}")
            return f"Loading dashboard... {exc}", fig, [], []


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

    # ------------------------------------------------------------
    # Watch replay slider sync
    # ------------------------------------------------------------
    @app.callback(
        Output("replay-slider", "max", allow_duplicate=True),
        Output("replay-slider", "value", allow_duplicate=True),
        Input("watch-ui-refresh-trigger", "data"),
        Input("watch-load-request", "data"),
        State("main-tabs", "value"),
        prevent_initial_call=True,
    )
    def sync_watch_replay_slider(_render_trigger, _load_request, active_tab):
        if active_tab != "watch":
            return no_update, no_update

        try:
            info = replay_service.info()
            max_idx = max(1, int(info.get("max_index", 1) or 1))
            idx = max(1, int(info.get("current_index", 1) or 1))
            return max_idx, idx

        except Exception as exc:
            print(f"[WATCH SLIDER SYNC ERROR] {exc}", flush=True)
            return no_update, no_update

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

    register_strategy_script_store_callbacks(app, context)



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

    register_paper_callbacks(app, context)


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
