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

from config import DEFAULT_SYMBOL
from core.StrategyEngine import StrategyEngine
from core.BackTestEngine import BackTestEngine

from services.strategy_overlay_service import StrategyOverlayService
from services.bar_view_service import BarViewService
from services.chart_viewport_service import ChartViewportService

from renderers.watch_chart_renderer import WatchChartRenderer
from renderers.strategy_overlay_renderer import StrategyOverlayRenderer

from callbacks_common import CallbackContext, _is_today_or_latest_replay_date
from callbacks_dashboard import (
    register_dashboard_callbacks,
    register_dashboard_chart_state_callbacks,
    register_dashboard_symbol_callbacks,
)
from callbacks_paper import register_paper_callbacks
from callbacks_replay import register_replay_callbacks, register_replay_slider_sync_callbacks
from callbacks_strategy import register_strategy_callbacks, register_strategy_script_store_callbacks
from callbacks_watch import (
    register_watch_callbacks,
    register_watch_chart_state_callbacks,
    register_watch_metrics_callbacks,
    register_watch_state_callbacks,
)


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

    # Registration order is part of the behaviour (see the warning at the top
    # of this file): each call sits where its callbacks used to be registered
    # when they all lived in this module. Do not regroup these by surface
    # without dumping app.callback_map order before and after.
    register_dashboard_symbol_callbacks(app, context)
    register_watch_state_callbacks(app, context)
    register_dashboard_chart_state_callbacks(app, context)
    register_watch_chart_state_callbacks(app, context)
    register_replay_callbacks(app, context)
    register_strategy_callbacks(app, context)
    register_dashboard_callbacks(app, context)
    register_watch_callbacks(app, context)
    register_replay_slider_sync_callbacks(app, context)
    register_watch_metrics_callbacks(app, context)
    register_strategy_script_store_callbacks(app, context)
    register_paper_callbacks(app, context)
