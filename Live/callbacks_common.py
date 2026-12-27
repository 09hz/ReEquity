"""Module-level helpers and constants shared by the callback modules.

Moved verbatim out of Live/callbacks.py (bd ReEquity-37j.4) so the per-surface
callback modules can import them without importing each other.
"""
from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import TYPE_CHECKING, Any

import pandas as pd
import plotly.graph_objects as go
from dash import html, no_update

if TYPE_CHECKING:
    from core.BackTestEngine import BackTestEngine
    from core.StrategyEngine import StrategyEngine
    from renderers.strategy_overlay_renderer import StrategyOverlayRenderer
    from renderers.watch_chart_renderer import WatchChartRenderer
    from services.bar_view_service import BarViewService
    from services.chart_viewport_service import ChartViewportService
    from services.strategy_overlay_service import StrategyOverlayService

RANGE_DAYS = {
    "1D": 1,
    "1W": 7,
    "1M": 30,
    "3M": 90,
    "1Y": 365,
    "5Y": 365 * 5,
}


def _build_metrics_strip(symbol: str, company: str, last, open_, updated_at, prefix: str = "USD"):
    if last is None:
        return [
            html.Div(f"{symbol} / {company}", className="metric-price"),
            html.Div("Waiting for data...", className="metric-muted"),
        ]

    last_f = float(last)
    open_f = float(open_) if open_ not in (None, 0) else last_f
    change = last_f - open_f
    pct = (change / open_f * 100) if open_f else 0.0
    cls = "metric-positive" if change >= 0 else "metric-negative"
    updated_text = updated_at.strftime("%A, %I:%M %p") if updated_at else "--"

    return [
        html.Div(f"{last_f:,.2f} {prefix}", className="metric-price"),
        html.Div(f"{change:+.2f} ({pct:+.2f}%)", className=cls),
        html.Div(f"{symbol} · {company}", className="metric-muted"),
        html.Div(f"Updated {updated_text}", className="metric-muted"),
    ]


def _build_watch_metrics_strip(
        symbol: str,
        company: str,
        last,
        open_,
        updated_at,
        prefix: str = "USD",
):
    return _build_metrics_strip(
        symbol,
        company,
        last,
        open_,
        updated_at,
        prefix=prefix,
    )


def _build_stats_grid_from_bars(df):
    if df is None or df.empty:
        return [
            html.Div(
                className="stat-card",
                children=[html.Div("No data loaded", className="stat-label")],
            )
        ]

    first = df.iloc[0]
    last = df.iloc[-1]

    open_v = float(first["open"])
    high_v = float(df["high"].max())
    low_v = float(df["low"].min())
    close_v = float(last["close"])
    volume_v = float(df["volume"].sum())

    def _stat_tile(label: str, value: str):
        return html.Div(
            className="stat-card stat-tile",
            children=[
                html.Div(label, className="stat-label stat-tile-label"),
                html.Div(value, className="stat-value stat-tile-value"),
            ],
        )

    return [
        _stat_tile("Open", f"{open_v:,.2f}"),
        _stat_tile("High", f"{high_v:,.2f}"),
        _stat_tile("Low", f"{low_v:,.2f}"),
        _stat_tile("Close", f"{close_v:,.2f}"),
        _stat_tile("Volume", f"{volume_v:,.0f}"),
    ]


def _empty_figure(title: str) -> go.Figure:
    fig = go.Figure()
    fig.update_layout(
        title=title,
        template="plotly_dark",
        paper_bgcolor="#0d1b4f",
        plot_bgcolor="#0d1b4f",
        font={"color": "#e8f1ff"},
        dragmode="pan",
        hovermode="x unified",
    )
    fig.update_xaxes(fixedrange=False, rangeslider_visible=False)
    fig.update_yaxes(fixedrange=False)
    return fig


def _safe_range_key(value, default="1D") -> str:
    value = str(value or default).upper()
    if value in {"1D", "1W", "1M", "3M", "1Y", "5Y", "MAX"}:
        return value
    return default


def _range_key_from_button(trigger_id: str | None, prefix: str, default="1D") -> str:
    if not trigger_id:
        return default

    raw = trigger_id.replace(prefix, "").lower()
    mapping = {
        "1d": "1D",
        "1w": "1W",
        "1m": "1M",
        "3m": "3M",
        "1y": "1Y",
        "5y": "5Y",
        "max": "MAX",
    }
    return mapping.get(raw, default)


def _clean_relayout_range(relayout_data):
    """
    Extract user-driven Plotly x/y ranges.

    Double-click reset/autorange returns live mode.
    Initial noise is ignored.
    """
    if not relayout_data:
        return no_update

    if (
        relayout_data.get("xaxis.autorange") is True
        or relayout_data.get("yaxis.autorange") is True
        or relayout_data.get("autosize") is True
    ):
        return {
            "mode": "live",
            "x_range": None,
            "y_range": None,
        }

    x0 = relayout_data.get("xaxis.range[0]")
    x1 = relayout_data.get("xaxis.range[1]")
    y0 = relayout_data.get("yaxis.range[0]")
    y1 = relayout_data.get("yaxis.range[1]")

    if x0 is not None and x1 is not None:
        return {
            "mode": "manual",
            "x_range": [x0, x1],
            "y_range": [y0, y1] if y0 is not None and y1 is not None else None,
        }

    if y0 is not None and y1 is not None:
        return {
            "mode": "manual",
            "x_range": None,
            "y_range": [y0, y1],
        }

    return no_update


def _clean_bars_for_view(bars: pd.DataFrame) -> pd.DataFrame:
    if bars is None or bars.empty:
        return pd.DataFrame(columns=["time", "open", "high", "low", "close", "volume"])

    df = bars.copy()
    df["time"] = pd.to_datetime(df["time"], errors="coerce")
    df = df.dropna(subset=["time", "high", "low"])

    return df


def _visible_window_from_bars(bars: pd.DataFrame, range_key: str):
    df = _clean_bars_for_view(bars)
    if df.empty:
        return None

    range_key = _safe_range_key(range_key)
    end_time = df["time"].max()

    if range_key == "MAX":
        start_time = df["time"].min()
    else:
        days = RANGE_DAYS.get(range_key, 1)
        start_time = end_time - timedelta(days=days)
        start_time = max(start_time, df["time"].min())

    return [start_time, end_time]


def _fit_y_axis_to_visible_bars(fig, bars: pd.DataFrame, x_range=None):
    """
    Fit y-axis only to visible candles. This prevents candles from becoming
    long, flat, or unreadable when Plotly preserves a bad y-axis range.
    """
    df = _clean_bars_for_view(bars)
    if df.empty:
        return fig

    visible = df
    if x_range:
        x0 = pd.to_datetime(x_range[0], errors="coerce")
        x1 = pd.to_datetime(x_range[1], errors="coerce")

        if pd.notna(x0) and pd.notna(x1):
            visible = df[(df["time"] >= x0) & (df["time"] <= x1)]

    if visible.empty:
        visible = df.tail(100)

    high = float(visible["high"].max())
    low = float(visible["low"].min())

    if high <= low:
        pad = max(abs(high) * 0.005, 0.01)
    else:
        pad = (high - low) * 0.08

    fig.update_yaxes(range=[low - pad, high + pad], fixedrange=False)
    return fig


def _apply_chart_view(fig, bars: pd.DataFrame, chart_state: dict | None, default_range="1D"):
    state = chart_state or {}
    mode = state.get("mode", "live")
    range_key = _safe_range_key(state.get("range_key"), default_range)

    if bars is None or bars.empty:
        return fig

    if mode == "manual":
        x_range = state.get("x_range")
        y_range = state.get("y_range")

        if x_range:
            fig.update_xaxes(range=x_range, fixedrange=False)
            fig = _fit_y_axis_to_visible_bars(fig, bars, x_range)

        if y_range:
            fig.update_yaxes(range=y_range, fixedrange=False)

        return fig

    x_range = _visible_window_from_bars(bars, range_key)
    if x_range:
        fig.update_xaxes(range=x_range, fixedrange=False)

    fig = _fit_y_axis_to_visible_bars(fig, bars, x_range)
    return fig

def _is_today_or_latest_replay_date(replay_date) -> bool:
    """
    Live market paper trading should only be available when the Watch tab
    is using today's date or no date/latest mode.
    """
    if not replay_date:
        return True

    try:
        selected = pd.to_datetime(replay_date, errors="coerce")
        if pd.isna(selected):
            return False

        return selected.date() == datetime.now().date()
    except Exception:
        return False

def _env_flag(name: str, default: bool = True) -> bool:
    try:
        import os

        raw = os.getenv(name)
        if raw is None:
            return bool(default)

        value = str(raw).strip().lower()
        if value in {"1", "true", "yes", "y", "on", "enabled"}:
            return True
        if value in {"0", "false", "no", "n", "off", "disabled"}:
            return False
    except Exception:
        pass

    return bool(default)


def _replay_background_range_jobs_enabled() -> bool:
    return _env_flag("REPLAY_BACKGROUND_RANGE_JOBS_ENABLED", True)


def _replay_job_snapshot_to_store(snapshot):
    if snapshot is None:
        return None

    try:
        from dataclasses import asdict

        data = asdict(snapshot)
    except Exception:
        data = {
            "job_id": getattr(snapshot, "job_id", None),
            "status": getattr(snapshot, "status", None),
            "message": getattr(snapshot, "message", ""),
            "percent": getattr(snapshot, "percent", 0.0),
            "progress_current": getattr(snapshot, "progress_current", 0),
            "progress_total": getattr(snapshot, "progress_total", 1),
            "error": getattr(snapshot, "error", None),
            "result_summary": getattr(snapshot, "result_summary", {}) or {},
        }

        request = getattr(snapshot, "request", None)
        if request is not None:
            data["request"] = {
                "symbol": getattr(request, "symbol", ""),
                "timeframe": getattr(request, "timeframe", ""),
                "start_date": getattr(request, "start_date", ""),
                "end_date": getattr(request, "end_date", ""),
                "speed": getattr(request, "speed", 1.0),
                "force_refresh": getattr(request, "force_refresh", False),
                "metadata": getattr(request, "metadata", {}) or {},
            }

    return data


def _replay_job_cancel_pending_view(snapshot) -> tuple[str, bool]:
    """(status text, cancel disabled) for a running job whose Cancel was pressed.

    The worker only stops between trading days, so the job stays "running" for
    up to one provider request. Saying so, and disabling the button, keeps the
    Watch tab from looking stuck (bd ReEquity-7zv).
    """
    return (
        f"Cancelling replay load · stopping after the day in flight "
        f"({snapshot.request.symbol} {snapshot.request.timeframe}).",
        True,
    )


def _replay_job_display_percent(snapshot) -> float | None:
    """Percent of a replay range job the loader has actually completed.

    None means nothing has been measured yet. The UI then shows no percentage:
    elapsed time says nothing about how much of a range is loaded.
    """
    if str(getattr(snapshot, "status", "") or "") == "succeeded":
        return 100.0

    if int(getattr(snapshot, "progress_current", 0) or 0) <= 0:
        return None

    return max(0.0, min(100.0, float(getattr(snapshot, "percent", 0.0) or 0.0)))

def _replay_job_progress_children(snapshot):
    if snapshot is None:
        return ""

    try:
        req = snapshot.request
        symbol = str(getattr(req, "symbol", "") or "").upper()
        timeframe = str(getattr(req, "timeframe", "") or "")
        start_date = str(getattr(req, "start_date", "") or "")
        end_date = str(getattr(req, "end_date", "") or "")
        status = str(getattr(snapshot, "status", "") or "")
        message = str(getattr(snapshot, "message", "") or "")
        percent = _replay_job_display_percent(snapshot)
        current = int(getattr(snapshot, "progress_current", 0) or 0)
        total = int(getattr(snapshot, "progress_total", 1) or 1)
        error = getattr(snapshot, "error", None)
    except Exception:
        return ""

    title = f"{symbol} {timeframe} replay range"
    dates = f"{start_date} {end_date}" if start_date or end_date else ""

    rows = None
    try:
        rows = (getattr(snapshot, "result_summary", {}) or {}).get("rows")
    except Exception:
        rows = None

    detail_parts = []
    if dates:
        detail_parts.append(dates)
    if status in {"queued", "running"} and current == 0 and total <= 1:
        detail_parts.append("background loader active")
    elif current or total:
        detail_parts.append(f"{current}/{total} days")
    if rows is not None and status == "succeeded":
        try:
            detail_parts.append(f"{int(rows):,} bars")
        except Exception:
            detail_parts.append(f"{rows} bars")
    if error and status in {"failed", "cancelled"}:
        detail_parts.append(str(error))

    status_text = status if percent is None else f"{status} · {percent:.0f}%"

    # An unmeasured job that is still active gets an animated "working" track;
    # one that ended without measuring anything gets an empty one.
    track_class = "replay-range-progress-track"
    fill = None
    if percent is not None:
        fill = html.Div(
            className="replay-range-progress-fill",
            style={"width": f"{percent:.0f}%"},
        )
    elif status in {"queued", "running"}:
        track_class += " replay-range-progress-indeterminate"

    return html.Div(
        className=f"replay-range-progress-box replay-range-progress-{status}",
        children=[
            html.Div(
                className="replay-range-progress-topline",
                children=[
                    html.Span(title, className="replay-range-progress-title"),
                    html.Span(status_text, className="replay-range-progress-status"),
                ],
            ),
            html.Div(className=track_class, children=fill),
            html.Div(message or "Working...", className="replay-range-progress-message"),
            html.Div(" · ".join(detail_parts), className="replay-range-progress-detail"),
        ],
    )

REPLAY_ACTIVE_RENDER_BAR_LIMIT = 1800
REPLAY_ACTIVE_METRICS_UPDATE_EVERY = 8
WATCH_UI_REFRESH_MIN_SECONDS = 0.75


def _default_chart_state(range_key="1D"):
    return {
        "mode": "live",
        "range_key": range_key,
        "x_range": None,
        "y_range": None,
    }


@dataclass
class CallbackContext:
    """Everything a register_<surface>_callbacks(app, context) function may use.

    Built once in callbacks.register_callbacks() and handed to every surface.
    The services are shared, never rebuilt per surface: the renderers carry
    caches. Callable fields are closure helpers used by more than one surface.

    The parameter carrying it is named ``context``, not ``ctx``: the callback
    modules import dash's ``ctx`` and their callbacks read ``ctx.triggered_id``.
    """

    rt: Any
    replay_service: Any
    symbol_options: Any
    timeframe_map: Any
    paper_trading_service: Any
    paper_state_cache: Any
    market_data_provider: Any
    strategy_engine: StrategyEngine
    strategy_overlay_service: StrategyOverlayService
    bar_view_service: BarViewService
    chart_viewport_service: ChartViewportService
    watch_chart_renderer: WatchChartRenderer
    strategy_overlay_renderer: StrategyOverlayRenderer
    backtest_engine: BackTestEngine
    paper_current_price_and_time: Callable[..., Any]
