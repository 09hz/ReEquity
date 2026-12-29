"""A button never sits inside an auto-fit field grid (bd ReEquity-3d0.9 / F1).

The field grids in this app are all
``grid-template-columns: repeat(auto-fit, minmax(<field-min>, 1fr))`` with the
default ``align-items: stretch``. A ``<button>`` placed in one therefore gets a
whole 1fr column AND is pulled to the height of the tallest label+input field
box beside it. Measured on Watch ▸ Strategy Lab ▸ Backtest at 1440px: Run
Backtest rendered **455 x 88 px** while every other button on that screen was
40 px tall; at 760px it was 231 x 88.

This is the class of defect CSS can create and only Python can see: the
stylesheet is correct in isolation, the layout is correct in isolation, and the
bug is the combination. So the guard reads the real layout, not the CSS.

It also pins the Run Backtest button's style. It carried ``strategy-help-btn``
-- the grey help-text style -- which made the one action on the panel the
quietest thing on it.
"""

from __future__ import annotations

from collections.abc import Iterator
from typing import Any

import pytest
from dash import html

pytestmark = pytest.mark.smoke

# Every container whose CSS is repeat(auto-fit, minmax(..., 1fr)) over FIELDS.
# A button in one of these is the defect. Keep in step with
# Live/assets/style.workstation.css.
FIELD_GRID_CLASSES = frozenset(
    {
        "strategy-backtest-controls",
        "strategy-help-controls",
        "experiments-controls",
        "research-analyst-controls",
        "autolab-grid-controls",
        "macro-overlay-controls",
        "autolab-theme-summary",
        "experiments-count-grid",
    }
)

# The classes style.workstation.css fills with --action-bg.
PRIMARY_CLASSES = frozenset(
    {
        "primary",
        "primary-button",
        "autolab-button-primary",
        "data-library-button-primary",
        "strategy-run-btn",
    }
)


def _classes(node: Any) -> set[str]:
    return set((getattr(node, "className", None) or "").split())


def _components(root: Any) -> Iterator[Any]:
    stack = [root]
    while stack:
        item = stack.pop()
        if isinstance(item, (list, tuple)):
            stack.extend(item)
            continue
        if not hasattr(item, "to_plotly_json"):
            continue
        yield item
        children = getattr(item, "children", None)
        if children is not None:
            stack.append(children)


def _direct_children(node: Any) -> list[Any]:
    children = getattr(node, "children", None)
    if children is None:
        return []
    if not isinstance(children, (list, tuple)):
        children = [children]
    return [child for child in children if hasattr(child, "to_plotly_json")]


def _layouts() -> list[Any]:
    from services.experiments.ui import build_experiments_layout
    from ui.auto_lab_ui import build_auto_lab_tab
    from ui.macro_overlay_ui import build_macro_overlay_panel
    from ui.newsroom_ui import build_newsroom_tab
    from ui.tabs_ui import build_watch_tab

    return [
        build_watch_tab([{"label": "MSFT", "value": "MSFT"}], "MSFT"),
        build_newsroom_tab(),
        build_auto_lab_tab(),
        build_experiments_layout(),
        build_macro_overlay_panel(),
    ]


def test_no_button_is_a_direct_child_of_a_field_grid() -> None:
    offenders = []
    grids = 0
    for layout in _layouts():
        for node in _components(layout):
            if not (_classes(node) & FIELD_GRID_CLASSES):
                continue
            grids += 1
            for child in _direct_children(node):
                if isinstance(child, html.Button):
                    offenders.append(
                        f"{sorted(_classes(node))} contains button "
                        f"{getattr(child, 'id', None) or child.children!r}"
                    )

    assert grids, "found no field grid at all; the scan is not looking at anything"
    assert not offenders, (
        "a button inside an auto-fit field grid is stretched to the field "
        "height and takes a whole column:\n  " + "\n  ".join(offenders)
    )


def test_run_backtest_is_a_primary_action_in_its_own_row() -> None:
    from ui.tabs_ui import build_watch_tab

    watch = build_watch_tab([{"label": "MSFT", "value": "MSFT"}], "MSFT")
    buttons = [
        node for node in _components(watch) if getattr(node, "id", None) == "strategy-run-backtest"
    ]
    assert len(buttons) == 1, "expected exactly one Run Backtest button"
    button = buttons[0]

    assert _classes(button) & PRIMARY_CLASSES, (
        "Run Backtest is the action of the Backtest panel and must carry a "
        f"primary class, not {sorted(_classes(button))}"
    )

    parents = [node for node in _components(watch) if button in _direct_children(node)]
    assert parents, "could not find the button's parent"
    for parent in parents:
        assert not (_classes(parent) & FIELD_GRID_CLASSES), (
            f"Run Backtest is back inside {sorted(_classes(parent))}"
        )


def test_an_action_row_inside_a_field_grid_spans_the_grid() -> None:
    """A row of buttons that is one cell of an auto-fit grid stacks its buttons.

    Measured on the Newsroom's Macro Overlay at 1440px: the three action
    buttons sat one above the other in a 220px cell (bd ReEquity-3d0.9).
    """
    from stylesheet import declarations, css_rules
    from ui.macro_overlay_ui import build_macro_overlay_panel

    rows_in_grids = set()
    for node in _components(build_macro_overlay_panel()):
        if _classes(node) & FIELD_GRID_CLASSES:
            for child in _direct_children(node):
                for cls in _classes(child):
                    if cls.endswith("button-row"):
                        rows_in_grids.add((sorted(_classes(node) & FIELD_GRID_CLASSES)[0], cls))
    assert rows_in_grids, "expected the Macro Overlay action row inside its field grid"
    rules = css_rules()
    for grid, row in rows_in_grids:
        span = declarations(rules, f".{grid} > .{row}").get("grid-column")
        assert span == "1 / -1", f".{grid} > .{row} must span the grid, got {span!r}"
