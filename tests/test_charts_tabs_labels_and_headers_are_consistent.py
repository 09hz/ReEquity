"""One chart theme, labelled controls, one symbol header, flat Experiments tabs.

bd ReEquity-fmx, audit 2026-12-29 (M7, L3-L5, L7). Measured in Chromium
before the fix:

* Markets and Watch plotted on navy #0d1b4f, Strategy Lab on #10101a, the
  candlestick helper on pure black, Economic Trends on #08080b; the modebar's
  active tool was a solid white block (the stylesheet's generic ``.active``).
* Nav tabs: label 2px from the top of a 44px tab; ``<html>`` without ``lang``;
  all 28 Auto Lab inputs without a label.
* While waiting for bars, Markets/Watch repeated "MSFT / Microsoft
  Corporation" in the big monospace price style under the same top-bar title.
* Experiments: Dash's default white selected sub-tab; the store diagnostics
  ("Status: PASS / Backend / Repo") above the content.

Keyboard access to the tabs is behaviour only a browser can show; it is
covered in tests/browser/test_navigation_is_keyboard_reachable.py.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

import pandas as pd
import plotly.io as pio
import pytest
from dash import dcc, html
from stylesheet import css_rules, declarations, root_tokens

pytestmark = pytest.mark.smoke

LIVE = Path(__file__).resolve().parents[1] / "Live"
THEME_MODULE = LIVE / "ui" / "chart_theme.py"


def _walk(node: Any):
    if isinstance(node, (list, tuple)):
        for item in node:
            yield from _walk(item)
        return
    if not hasattr(node, "to_plotly_json"):
        return
    yield node
    children = getattr(node, "children", None)
    if children is not None:
        yield from _walk(children)


@pytest.fixture(scope="module")
def rules():
    return css_rules()


@pytest.fixture
def theme():
    from ui.chart_theme import install_chart_theme

    previous = pio.templates.default
    name = install_chart_theme()
    yield pio.templates[name]
    pio.templates.default = previous


# --- chart theme ---------------------------------------------------------------


def test_the_chart_template_uses_the_stylesheet_tokens(theme, rules) -> None:
    from ui.chart_theme import TOKENS

    tokens = root_tokens(rules)
    for name, value in TOKENS.items():
        assert tokens.get(name, "").lower() == value.lower(), (
            f"chart_theme.TOKENS[{name!r}] = {value} but the stylesheet says {tokens.get(name)}"
        )
    layout = theme.layout
    assert layout.paper_bgcolor == layout.plot_bgcolor == TOKENS["--surface"]
    assert layout.font.color == TOKENS["--ink"]
    assert layout.xaxis.gridcolor == layout.yaxis.gridcolor == TOKENS["--line"]
    assert layout.modebar.bgcolor == "rgba(0,0,0,0)"


def _figures():
    from renderers.watch_chart_renderer import WatchChartRenderer
    from services.research.trends.callbacks import build_trend_figure
    from ui.chart_theme import empty_figure
    from utils.chart_utils import create_candlestick_figure

    bars = pd.DataFrame(
        {
            "time": pd.date_range("2025-01-02 10:00", periods=3, freq="min"),
            "open": [1.0, 2.0, 3.0],
            "high": [2.0, 3.0, 4.0],
            "low": [0.5, 1.5, 2.5],
            "close": [1.5, 2.5, 3.5],
            "volume": [10, 20, 30],
        }
    )
    return {
        # Markets and Watch had one empty-figure builder each; both now use
        # the shared ui.chart_theme.empty_figure (bd ReEquity-8j5).
        "empty": empty_figure("No candles returned for MSFT (1D)", title="MSFT · 1 min"),
        "watch empty": WatchChartRenderer().base_candles(
            chart_bars=pd.DataFrame(), symbol="MSFT", display_timeframe="1 min", current_price=None
        ),
        "trends": build_trend_figure(),
        "candlestick": create_candlestick_figure(bars, "MSFT", "1 min"),
    }


def test_every_figure_builder_takes_the_shared_template(theme) -> None:
    from ui.chart_theme import TOKENS

    for name, figure in _figures().items():
        layout = figure.to_plotly_json()["layout"]
        own = {k: layout[k] for k in ("paper_bgcolor", "plot_bgcolor") if k in layout}
        assert not own, (
            f"{name} figure sets its own background {own}: the navy charts came from this"
        )
        assert layout["template"]["layout"]["plot_bgcolor"] == TOKENS["--surface"], name


def test_no_module_but_the_theme_picks_chart_colours() -> None:
    pattern = re.compile(r"\b(paper_bgcolor|plot_bgcolor)\s*=|template\s*=\s*[\"']plotly")
    offenders = []
    for path in LIVE.rglob("*.py"):
        if path == THEME_MODULE or "tests" in path.parts:
            continue
        for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
            if pattern.search(line):
                offenders.append(f"{path.relative_to(LIVE)}:{number}: {line.strip()}")
    assert not offenders, "chart colours belong in ui/chart_theme.py only:\n" + "\n".join(offenders)


def test_the_app_installs_the_theme_and_declares_its_language(app_module) -> None:
    from ui.chart_theme import TEMPLATE_NAME

    assert pio.templates.default == TEMPLATE_NAME
    assert '<html lang="en">' in app_module.app.index_string


def test_the_modebar_active_tool_is_not_painted_by_the_active_rule(rules) -> None:
    bare = [selectors for media, selectors, _ in rules if ".active" in selectors]
    assert not bare, (
        "a bare .active rule also matches Plotly's .modebar-btn.active and painted "
        f"the active tool as a white block: {bare}"
    )
    assert declarations(rules, ".active:not(.modebar-btn)").get("background")


# --- navigation tabs -------------------------------------------------------------


def test_tab_labels_are_centred_in_the_tab(rules) -> None:
    decls = declarations(rules, ".nav-group")
    assert decls.get("display", "").startswith("flex"), decls
    assert decls.get("align-items") == "center" and decls.get("justify-content") == "center"
    assert declarations(rules, ".main-tab").get("align-items") == "center"


def test_narrow_tab_bars_fill_their_width(rules) -> None:
    narrow = declarations(rules, ".nav-group", "@media (max-width: 760px)")
    assert narrow.get("flex", "").split()[0] == "1", (
        f"five fixed 128px group tabs left a fifth of the bar empty at 760px: {narrow}"
    )


def test_the_tab_keyboard_script_is_served_from_assets() -> None:
    script = LIVE / "assets" / "tab_a11y.js"
    text = script.read_text(encoding="utf-8")
    for needle in ('"tablist"', '"tab"', "aria-selected", "tabindex", "ArrowRight", "Enter"):
        assert needle in text, f"tab_a11y.js lost {needle}"


# --- labels ----------------------------------------------------------------------


def test_every_auto_lab_control_has_a_label() -> None:
    from ui.auto_lab_ui import build_auto_lab_tab

    nodes = list(_walk(build_auto_lab_tab()))
    controls = [
        n.id
        for n in nodes
        if isinstance(n, (dcc.Input, dcc.Textarea, dcc.Dropdown)) and isinstance(n.id, str)
    ]
    labelled = {getattr(n, "htmlFor", None) for n in nodes if isinstance(n, html.Label)}
    assert len(controls) >= 25
    missing = [cid for cid in controls if cid not in labelled]
    assert not missing, f"Auto Lab controls without a <label for>: {missing}"


# --- symbol header ---------------------------------------------------------------


def test_waiting_metrics_strip_does_not_repeat_the_symbol_header() -> None:
    from callbacks_common import _build_metrics_strip

    strip = _build_metrics_strip("MSFT", "Microsoft Corporation", None, None, None)
    classes = [getattr(node, "className", "") for node in _walk(strip)]
    texts = " ".join(str(getattr(node, "children", "")) for node in _walk(strip))
    assert "metric-price" not in classes, "the monospace price slot repeated the symbol header"
    assert "Microsoft" not in texts and "MSFT" not in texts


def _fake_snapshot():
    from datetime import datetime
    from types import SimpleNamespace

    bars = pd.DataFrame(
        {
            "time": pd.date_range("2025-01-02 10:00", periods=3, freq="min"),
            "open": [1.0, 2.0, 3.0],
            "high": [2.0, 3.0, 4.0],
            "low": [0.5, 1.5, 2.5],
            "close": [1.5, 2.5, 3.5],
            "volume": [10, 20, 30],
        }
    )
    return SimpleNamespace(bars=bars, last=3.5, updated_at=datetime(2025, 1, 2, 10, 3))


@pytest.mark.parametrize("state", ["loading", "quoting"])
def test_markets_quote_strip_does_not_repeat_the_symbol_header(
    app_module, monkeypatch, state
) -> None:
    """The monospace quote strip sits beside the pair title; it gives status only.

    Both the "Loading live data" state (no snapshot yet) and a live quote.
    """
    from contextvars import copy_context

    from dash._callback_context import context_value
    from dash._utils import AttributeDict

    if state == "quoting":
        monkeypatch.setattr(app_module.rt, "request_symbol", lambda *_a, **_k: None)
        monkeypatch.setattr(app_module.rt, "get_snapshot", lambda *_a, **_k: _fake_snapshot())

    entries = [
        entry
        for entry in app_module.app.callback_map.values()
        if any(
            out.component_id == "quote-strip"
            for out in (entry["output"] if isinstance(entry["output"], list) else [entry["output"]])
        )
    ]
    render = entries[0]["callback"].__wrapped__
    company = app_module.rt.get_company_name("AAPL")

    def run():
        context_value.set(
            AttributeDict(triggered_inputs=[{"prop_id": "main-tabs.value", "value": "dashboard"}])
        )
        return render(0, "AAPL", "1 min", {}, "dashboard")

    strip, *_ = copy_context().run(run)
    assert strip.startswith("LIVE"), strip
    assert ("Last 3.50" in strip) == (state == "quoting"), strip
    assert "AAPL" not in strip and company not in strip, (
        f"the quote strip repeated the pair title in monospace: {strip!r}"
    )


# --- experiments -----------------------------------------------------------------


def test_experiments_sub_tabs_use_the_app_tab_style(rules) -> None:
    from services.experiments.ui import build_experiments_layout

    tabs = [n for n in _walk(build_experiments_layout()) if isinstance(n, dcc.Tab)]
    assert tabs
    for tab in tabs:
        assert tab.className == "experiments-view-tab", tab.label
        assert tab.selected_className == "experiments-view-tab-selected", tab.label
    selected = declarations(rules, ".experiments-view-tab-selected")
    assert selected.get("background", "").startswith("var(--surface"), selected


def test_experiments_diagnostics_come_after_the_content() -> None:
    from services.experiments.ui import build_experiments_layout

    page = build_experiments_layout().children

    def index_of(component_id: str) -> int:
        for i, child in enumerate(page):
            if any(getattr(n, "id", None) == component_id for n in _walk(child)):
                return i
        raise AssertionError(f"#{component_id} not on the page")

    assert index_of("experiments-status") > index_of("experiments-views"), (
        "the Status/Backend/Repo box was the first thing on the page"
    )
