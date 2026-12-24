"""Tab labels, tab values and tab builders name the same thing.

bd ReEquity-3d0.4: labels were renamed without their values, so "Newsroom"
answered to value "quotes" and "Settings" to "charts", built by functions
called build_quotes_tab and build_charts_tab. bd ReEquity-zna.3: the "Quant
Dashboard" became "Experiments" (decided in bd ReEquity-zna.1).

These tests guard the class of bug, not the current list: every word of a tab
value appears in its label (so "auto-lab" for "AI Auto Lab" is fine, and
"quotes" for "Newsroom" is not), and the stale builder aliases do not come back.
"""
from __future__ import annotations

import re

import pytest


def _slug(label: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", label.lower()).strip("-")


def _main_tabs(layout):
    stack = [layout]
    while stack:
        node = stack.pop()
        if getattr(node, "id", None) == "main-tabs":
            children = node.children
            return children if isinstance(children, (list, tuple)) else [children]
        children = getattr(node, "children", None)
        if isinstance(children, (list, tuple)):
            stack.extend(children)
        elif children is not None and not isinstance(children, (str, int, float)):
            stack.append(children)
    return []


def test_every_tab_value_names_its_label(app_module):
    tabs = [t for t in _main_tabs(app_module.app.layout) if type(t).__name__ == "Tab"]
    assert len(tabs) >= 7
    mismatched = {
        t.label: t.value
        for t in tabs
        if not set(t.value.split("-")) <= set(_slug(t.label).split("-"))
    }
    assert not mismatched, f"tab values that name something other than their label: {mismatched}"


@pytest.mark.parametrize(
    "module_name, stale",
    [
        ("ui.tabs_ui", "build_quotes_tab"),
        ("ui.tabs_ui", "build_charts_tab"),
        ("ui.settings_ui", "build_charts_tab"),
    ],
)
def test_stale_builder_aliases_are_gone(module_name, stale):
    module = __import__(module_name, fromlist=["_"])
    assert not hasattr(module, stale), f"{module_name}.{stale} is a stale alias; build the tab by its real name"


def test_no_quant_brand_in_the_experiments_screen():
    from dash import html

    from services.quant_dashboard import ui

    def texts(node):
        if isinstance(node, str):
            yield node
            return
        children = getattr(node, "children", None)
        if isinstance(children, (list, tuple)):
            for child in children:
                yield from texts(child)
        elif children is not None:
            yield from texts(children)

    page = list(texts(ui.build_quant_dashboard_layout()))
    assert "Experiments" in page, page[:10]
    empty_counts = ui.render_counts({})
    assert isinstance(empty_counts, html.Div)
    shown = page + list(texts(empty_counts)) + [ui.coerce_payload(object())["message"]]
    branded = [t for t in shown if re.search(r"\bquant\b", t, re.IGNORECASE)]
    assert not branded, f"user-facing strings still carry the Quant brand: {branded}"
