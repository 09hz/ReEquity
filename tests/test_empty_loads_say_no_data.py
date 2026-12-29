"""A load that returns no rows says so; it never claims to be loading forever.

bd ReEquity-8j5 (audit 2026-12-29, H3). With no bars - the CSV provider with no
files, IBKR off-hours, a symbol with no data - Markets said "Loading live
candles..." forever, Watch's chart said "Loading Replay Cursor data..." beside
a status line saying "No replay history returned", Economic Trends drew bare
-1..6 axes, and the Newsroom lists were blank. Every empty figure now comes
from ui.chart_theme.empty_figure and every empty list from
ui.chart_theme.empty_panel_message.
"""

from __future__ import annotations

from datetime import datetime
from types import SimpleNamespace
from typing import Any

import pandas as pd
import pytest

from tests.stylesheet import css_rules, declarations

OHLCV = ["time", "open", "high", "low", "close", "volume"]


def _walk(node: Any):
    if isinstance(node, (list, tuple)):
        for item in node:
            yield from _walk(item)
        return
    if not hasattr(node, "to_plotly_json"):
        return
    yield node
    yield from _walk(getattr(node, "children", None))


def _texts(node: Any) -> str:
    if isinstance(node, str):
        return node
    return " ".join(
        str(n.children) for n in _walk(node) if isinstance(getattr(n, "children", None), str)
    )


def _figure_texts(figure) -> tuple[str, str]:
    """(title, centred empty-state message) of a figure."""
    layout = figure.to_plotly_json()["layout"]
    title = layout.get("title") or {}
    title = title.get("text", "") if isinstance(title, dict) else str(title)
    notes = [
        n.get("text", "") for n in layout.get("annotations") or [] if not n.get("showarrow", True)
    ]
    return title or "", " ".join(notes)


class _FakeApp:
    """Collects callbacks by their first output id instead of registering them."""

    def __init__(self) -> None:
        self.callbacks: dict[str, Any] = {}

    def callback(self, *args, **_kwargs):
        first = args[0]

        def decorate(func):
            self.callbacks[f"{first.component_id}.{first.component_property}"] = func
            return func

        return decorate


# --- the two helpers ---------------------------------------------------------


def test_empty_figure_states_its_message_on_hidden_axes() -> None:
    from ui.chart_theme import TOKENS, empty_figure

    figure = empty_figure("No candles returned for MSFT (1D)", title="MSFT · 1 min", height=300)
    layout = figure.to_plotly_json()["layout"]

    assert _figure_texts(figure) == ("MSFT · 1 min", "No candles returned for MSFT (1D)")
    assert layout["xaxis"]["visible"] is False and layout["yaxis"]["visible"] is False, (
        "an empty figure drew the bare -1..6 grid"
    )
    assert not figure.data
    assert layout["height"] == 300
    # Styled by the one chart theme (bd ReEquity-fmx), never its own colours.
    assert "paper_bgcolor" not in layout and "plot_bgcolor" not in layout
    assert layout["annotations"][0]["font"]["color"] == TOKENS["--muted-strong"]


def test_empty_panel_message_is_one_styled_line() -> None:
    from ui.chart_theme import EMPTY_STATE_CLASS, empty_panel_message

    node = empty_panel_message("No results yet.")
    assert node.children == "No results yet."
    assert node.className == EMPTY_STATE_CLASS
    assert declarations(css_rules(), f".{EMPTY_STATE_CLASS}").get("color") == "var(--muted-strong)"


# --- Markets ---------------------------------------------------------------------


class _UnstartedRealTime:
    """RealTimeIB in CSV mode: never started, so nothing is ever loaded."""

    def __init__(self) -> None:
        self.requested: list[str] = []

    def request_symbol(self, symbol):
        self.requested.append(symbol)

    def get_company_name(self, symbol):
        return f"{symbol} Corp"

    def get_snapshot(self, symbol, timeframe):
        raise ValueError(f"No loaded state for {symbol} 1 min")


class _EmptyLoadRealTime(_UnstartedRealTime):
    """RealTimeIB after IBKR answered a history request with rows=0."""

    def get_snapshot(self, symbol, timeframe):
        return SimpleNamespace(
            bars=pd.DataFrame(columns=OHLCV), last=None, updated_at=datetime(2026, 12, 29, 10)
        )


def _markets_render(monkeypatch, rt, provider):
    import callbacks_dashboard

    app = _FakeApp()
    callbacks_dashboard.register_dashboard_callbacks(
        app, SimpleNamespace(rt=rt, market_data_provider=provider)
    )
    render = app.callbacks["quote-strip.children"]

    def run(range_key: str | None, trigger: str = "dashboard-chart-state"):
        monkeypatch.setattr(callbacks_dashboard, "ctx", SimpleNamespace(triggered_id=trigger))
        state = {"range_key": range_key} if range_key else {}
        return render(0, "MSFT", "1 min", state, "dashboard")

    return run


def _assert_no_candles(result, range_key: str) -> None:
    strip, figure, metrics, stats = result
    title, message = _figure_texts(figure)
    assert message == f"No candles returned for MSFT ({range_key})", message
    everything = " ".join([strip, title, message, _texts(metrics), _texts(stats)])
    assert "Loading" not in everything and "Waiting" not in everything, everything
    assert strip == "LIVE · No candles returned"
    # The pair title names the symbol; the strip beneath it does not (bd ReEquity-fmx).
    assert _texts(metrics) == f"No candles returned ({range_key}, interval 1 min)."


@pytest.mark.parametrize(
    "rt_factory, provider_factory",
    [
        # CSV mode: the unstarted RealTimeIB has nothing; the CSV provider has no files.
        (_UnstartedRealTime, "csv"),
        # IBKR mode: the provider wraps the same rt, whose load returned 0 rows.
        (_EmptyLoadRealTime, "ibkr"),
    ],
    ids=["csv-no-files", "ibkr-rows-0"],
)
def test_markets_says_no_candles_for_an_empty_load(
    monkeypatch, tmp_path, rt_factory, provider_factory
) -> None:
    from services.market_data.csv_provider import CSVMarketDataProvider
    from services.market_data.ibkr_provider import IBKRMarketDataProvider

    rt = rt_factory()
    provider = (
        CSVMarketDataProvider(root_dir=tmp_path)
        if provider_factory == "csv"
        else IBKRMarketDataProvider(rt)
    )
    run = _markets_render(monkeypatch, rt, provider)

    _assert_no_candles(run(None, trigger="main-tabs"), "1D")


def test_markets_range_buttons_change_the_no_data_message(monkeypatch, tmp_path) -> None:
    from services.market_data.csv_provider import CSVMarketDataProvider

    run = _markets_render(
        monkeypatch, _UnstartedRealTime(), CSVMarketDataProvider(root_dir=tmp_path)
    )

    messages = []
    for range_key in ("1D", "1W", "1Y"):
        result = run(range_key)
        _assert_no_candles(result, range_key)
        messages.append(_figure_texts(result[1])[1])
    assert len(set(messages)) == 3, "pressing 1D/1W/1Y left the chart unchanged"


def test_markets_waits_only_while_ibkr_has_not_answered(monkeypatch) -> None:
    """IBKR with the request still queued is a real wait - and it re-requests."""
    from services.market_data.ibkr_provider import IBKRMarketDataProvider

    rt = _UnstartedRealTime()
    run = _markets_render(monkeypatch, rt, IBKRMarketDataProvider(rt))

    strip, figure, _metrics, _stats = run("1D")
    assert "Loading live candles for MSFT" in _figure_texts(figure)[1]
    assert rt.requested == ["MSFT"]


# --- Watch -----------------------------------------------------------------------


def _empty_replay(tmp_path):
    from core.ReplayModule import ReplayEngine
    from services.bar_store import BarStore
    from services.market_data.csv_provider import CSVMarketDataProvider
    from services.replay_service import ReplayService

    provider = CSVMarketDataProvider(root_dir=tmp_path / "provider")
    return provider, ReplayService(provider, ReplayEngine(), bar_store=BarStore(tmp_path / "store"))


def test_an_empty_replay_load_records_why_and_a_full_one_clears_it(tmp_path) -> None:
    provider, replay = _empty_replay(tmp_path)
    assert replay.no_data_message is None

    status, info = replay.load_replay("MSFT", "1 min", replay_date="2026-12-29")
    assert status == "No replay history returned for MSFT (1 min, 2026-12-29)"
    assert replay.no_data_message == status

    day = tmp_path / "provider" / "MSFT" / "1_min"
    day.mkdir(parents=True)
    pd.DataFrame(
        {
            "time": pd.date_range("2026-12-28 09:30", periods=3, freq="min"),
            "open": [1.0, 2.0, 3.0],
            "high": [2.0, 3.0, 4.0],
            "low": [0.5, 1.5, 2.5],
            "close": [1.5, 2.5, 3.5],
            "volume": [10, 20, 30],
        }
    ).to_csv(day / "latest.csv", index=False)
    status, _info = replay.load_replay("MSFT", "1 min", replay_date=None)
    assert status.startswith("Replay loaded"), status
    assert replay.no_data_message is None


def test_watch_chart_repeats_the_replay_status_instead_of_loading(monkeypatch, tmp_path) -> None:
    import callbacks_watch
    from renderers.watch_chart_renderer import WatchChartRenderer
    from services.bar_view_service import BarViewService

    provider, replay = _empty_replay(tmp_path)
    status, _info = replay.load_replay("MSFT", "1 min", replay_date="2026-12-29")

    app = _FakeApp()
    context: Any = SimpleNamespace(
        replay_service=replay,
        market_data_provider=provider,
        paper_trading_service=None,
        strategy_overlay_service=None,
        bar_view_service=BarViewService(),
        chart_viewport_service=None,
        watch_chart_renderer=WatchChartRenderer(),
        strategy_overlay_renderer=None,
    )
    callbacks_watch.register_watch_callbacks(app, context)
    render = app.callbacks["watch-chart.figure"]
    monkeypatch.setattr(callbacks_watch, "ctx", SimpleNamespace(triggered_id="watch-load-request"))

    figure = render(None, None, {}, None, {}, "1 min", 0, "watch", "MSFT", "replay", "2026-12-29")
    title, message = _figure_texts(figure)
    assert message == status, "the chart and the replay status line disagree"
    assert "Loading" not in title + message


def test_watch_metrics_strip_agrees_with_an_empty_replay(monkeypatch, tmp_path) -> None:
    import callbacks_watch
    from services.bar_view_service import BarViewService
    from ui.chart_theme import EMPTY_STATE_CLASS

    provider, replay = _empty_replay(tmp_path)
    replay.load_replay("MSFT", "1 min", replay_date="2026-12-29")

    app = _FakeApp()
    context: Any = SimpleNamespace(
        rt=_UnstartedRealTime(),
        replay_service=replay,
        market_data_provider=provider,
        bar_view_service=BarViewService(),
    )
    callbacks_watch.register_watch_metrics_callbacks(app, context)
    render = app.callbacks["watch-metrics-strip.children"]
    monkeypatch.setattr(callbacks_watch, "ctx", SimpleNamespace(triggered_id="watch-load-request"))

    strip = render(None, None, "1 min", 0, "watch", "MSFT", "replay", "2026-12-29")
    assert [node.className for node in strip] == [EMPTY_STATE_CLASS]
    assert _texts(strip) == "No replay data loaded.", "the strip still said Waiting for data..."


def test_watch_live_snapshot_with_no_bars_says_no_candles(tmp_path) -> None:
    from services.bar_view_service import BarViewService

    provider, replay = _empty_replay(tmp_path)
    view = BarViewService().build_watch_view(
        market_data_provider=provider,
        replay_service=replay,
        symbol="MSFT",
        display_timeframe="1 min",
        use_live_watch_data=True,
    )
    assert view.is_empty
    assert view.error == "No live candles returned for MSFT"


# --- Economic Trends -------------------------------------------------------------


def test_trend_chart_says_what_is_empty_instead_of_bare_axes() -> None:
    from services.research.trends.callbacks import build_trend_figure
    from services.research.trends.explorer import TrendResult

    nothing_asked = build_trend_figure()
    nothing_back = build_trend_figure(
        TrendResult(series=(), frequency="", notes=(), errors=("FRED: timeout",))
    )

    assert _figure_texts(nothing_asked)[1] == "No series loaded yet."
    assert _figure_texts(nothing_back)[1] == "No data returned for the selected series."
    for figure in (nothing_asked, nothing_back):
        layout = figure.to_plotly_json()["layout"]
        assert layout["xaxis"]["visible"] is False and layout["height"] == 560


# --- Newsroom --------------------------------------------------------------------


def _layout_node(layout, node_id: str):
    for node in _walk(layout):
        if getattr(node, "id", None) == node_id:
            return node
    pytest.fail(f"#{node_id} not in the layout")


def test_newsroom_results_and_evidence_queue_start_with_a_message() -> None:
    from services.research.newsroom_callbacks import NO_RECOMMENDATIONS_MESSAGE, NO_RESULTS_MESSAGE
    from ui.chart_theme import EMPTY_STATE_CLASS
    from ui.newsroom_ui import build_newsroom_tab

    layout = build_newsroom_tab()
    results = _layout_node(layout, "newsroom-results-list")
    queue = _layout_node(layout, "newsroom-recommendation-status")

    assert results.children.className == EMPTY_STATE_CLASS
    assert _texts(results) == NO_RESULTS_MESSAGE
    assert _texts(queue) == NO_RECOMMENDATIONS_MESSAGE


def test_newsroom_fetch_with_no_results_says_so(monkeypatch) -> None:
    from services.research import newsroom_callbacks
    from ui.chart_theme import EMPTY_STATE_CLASS

    monkeypatch.setattr(newsroom_callbacks, "_build_results", lambda *_a, **_k: [])
    app = _FakeApp()
    newsroom_callbacks.register_newsroom_callbacks(app)
    fetch = app.callbacks["newsroom-results-store.data"]

    store, options, values, cards, _status = fetch(1, "inflation", ["fred"])
    assert store == [] and options == [] and values == []
    assert [c.className for c in cards] == [EMPTY_STATE_CLASS]
    assert _texts(cards) == newsroom_callbacks.NO_RESULTS_MESSAGE
