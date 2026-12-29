"""AI Auto Lab: settings cards form one block, cash fits, reports get the width.

bd ReEquity-m5i, audit 2026-12-29 M1-M3. Measured in Chromium before the fix:

* The settings grid used ``align-items: center``: card tops at
  327/403/437/446/475px. After the layout pass the tops lined up but "Run
  limits" sat alone on a second row under ~450px of empty space, and its
  heading carried the field-label class instead of the card-title one.
* ``main-autolab-initial-cash`` / ``-target-cash``: half a card column, the
  container padded twice and the steppers padded like buttons, so a 152px box
  kept 54px for digits and "12000" showed as "120(".
* The Universe and Walk-Forward reports (wide tables) sat side by side in
  654px panes, wrapping every cell; the page was 8432px tall at 1440.

The layout is read through Python and the stylesheet by parsing it: the
defects were in their combination.
"""

from __future__ import annotations

import re
from typing import Any

import pytest
from dash import dcc, html
from stylesheet import css_rules, declarations, resolve, root_tokens

pytestmark = pytest.mark.smoke

SETTINGS_CARDS = {
    "autolab-settings-universe": "Universe settings",
    "autolab-settings-discovery": "AI Symbol Discovery",
    "autolab-settings-walk-forward": "Walk-forward settings",
    "autolab-settings-capital": "Capital assumptions",
    "autolab-settings-limits": "Run limits",
}
CASH_IDS = ("main-autolab-initial-cash", "main-autolab-target-cash")
#: The widest value the capital inputs accept (MAX_CAPITAL), in digits.
WIDEST_CASH_DIGITS = len("100000000")
#: Generous width of one digit at --fs-body (13px); Bahnschrift/Segoe measure 7.2px.
DIGIT_PX = 8


def _classes(node: Any) -> set[str]:
    return set((getattr(node, "className", None) or "").split())


def _walk(node: Any, parent: Any = None):
    if isinstance(node, (list, tuple)):
        for item in node:
            yield from _walk(item, parent)
        return
    if not hasattr(node, "to_plotly_json"):
        return
    yield node, parent
    children = getattr(node, "children", None)
    if children is not None:
        yield from _walk(children, node)


@pytest.fixture(scope="module")
def layout():
    from ui.auto_lab_ui import build_auto_lab_tab

    return build_auto_lab_tab()


@pytest.fixture(scope="module")
def rules():
    return css_rules()


def _px(value: str, tokens: dict[str, str]) -> float:
    resolved = resolve(value, tokens).strip()
    match = re.fullmatch(r"([\d.]+)px", resolved)
    assert match, f"expected a px length, got {value!r} -> {resolved!r}"
    return float(match.group(1))


def _settings_grid(layout):
    grids = [n for n, _ in _walk(layout) if "autolab-grid-controls" in _classes(n)]
    assert len(grids) == 1
    return grids[0]


def test_every_settings_card_is_a_bordered_card_with_a_card_title(layout, rules) -> None:
    cards = _settings_grid(layout).children
    found = {}
    for card in cards:
        assert "autolab-card" in _classes(card), f"settings card without card chrome: {card}"
        named = _classes(card) & set(SETTINGS_CARDS)
        assert len(named) == 1, f"settings card has no layout name: {_classes(card)}"
        heading = card.children[0]
        assert isinstance(heading, html.H3)
        found[named.pop()] = (heading.children, heading.className)
    assert {k: v[0] for k, v in found.items()} == SETTINGS_CARDS
    heading_classes = {v[1] for v in found.values()}
    assert heading_classes == {"surfaceTextWhite"}, (
        "Run limits used the field-label class for its title and looked like a "
        f"loose label, not a card: {heading_classes}"
    )
    card_css = declarations(rules, ".autolab-card")
    assert card_css.get("border", "").startswith("1px solid"), card_css


def test_settings_cards_share_a_top_edge_at_every_width(rules) -> None:
    aligned = [
        (media, decls["align-items"])
        for media, selectors, decls in rules
        if any(s.endswith(".autolab-grid-controls") for s in selectors) and "align-items" in decls
    ]
    assert aligned, "the settings grid declares no align-items"
    assert all(value in ("stretch", "start") for _, value in aligned), (
        f"align-items: center staggered the card tops (327/403/437/446/475px): {aligned}"
    )
    assert declarations(rules, ".autolab-grid-controls").get("align-items") == "stretch"


def test_tall_settings_cards_span_rows_so_short_ones_fill_beside_them(rules) -> None:
    for name in (
        "autolab-settings-discovery",
        "autolab-settings-walk-forward",
        "autolab-settings-capital",
    ):
        decls = declarations(rules, f".autolab-grid-controls > .{name}")
        assert decls.get("grid-row") == "span 2", (
            f".{name} must span two rows; without it Run limits sat alone on a "
            "second row under 450px of empty space"
        )
    columns = declarations(rules, ".autolab-grid-controls").get("grid-template-columns", "")
    assert columns.startswith("repeat(4,"), f"four explicit columns at full width, got {columns!r}"


def test_cash_inputs_take_the_card_width(layout, rules) -> None:
    by_id = {getattr(n, "id", None): (n, parent) for n, parent in _walk(layout)}
    for component_id in CASH_IDS:
        node, wrapper = by_id[component_id]
        assert isinstance(node, dcc.Input)
        assert "autolab-cash-field" in _classes(wrapper), f"#{component_id} has no cash wrapper"
    span = declarations(rules, ".autolab-two-col > .autolab-cash-field")
    assert span.get("grid-column") == "1 / -1"


def test_a_capped_number_box_leaves_room_for_the_largest_cash_value(rules) -> None:
    """The arithmetic the browser does, from the stylesheet's own numbers."""
    tokens = root_tokens(rules)
    box = _px("var(--field-max-num)", tokens)
    container = declarations(rules, ".dash-input-container")
    assert container.get("padding", "").startswith("0"), (
        "Dash puts the input's className on its container too: the shared input "
        "padding was applied twice"
    )
    stepper = declarations(rules, ".dash-input-container > .dash-input-stepper")
    assert stepper.get("padding") == "0", "steppers took the shared button padding (0 14px)"
    stepper_w = _px(stepper["width"], tokens)
    input_pad = _px("var(--control-pad-x)", tokens)
    room = box - 2 * stepper_w - 2 * input_pad - 2  # 1px border each side
    need = WIDEST_CASH_DIGITS * DIGIT_PX
    assert room >= need, f"{room}px of text room in a {box}px box; 100000000 needs {need}px"


def test_wide_reports_take_the_full_row(layout, rules) -> None:
    grids = [n for n, _ in _walk(layout) if "autolab-report-grid-wide" in _classes(n)]
    assert len(grids) == 1
    ids = {getattr(n, "id", None) for n, _ in _walk(grids[0])}
    assert {"main-autolab-universe-report", "main-autolab-walk-forward-report"} <= ids
    columns = declarations(rules, ".autolab-report-grid-wide").get("grid-template-columns")
    assert columns == "minmax(0, 1fr)", (
        "side by side, each report got 654px and its Return/path/Holdout "
        f"columns wrapped or clipped: {columns!r}"
    )


def test_strategy_scripts_are_collapsed_until_opened(layout) -> None:
    """Two 70vh code panes made a whole viewport of the page; content is kept."""
    by_id = {getattr(n, "id", None): parent for n, parent in _walk(layout)}
    for component_id in ("main-autolab-universe-script", "main-autolab-walk-forward-script"):
        card = by_id[component_id]
        assert isinstance(card, html.Details), f"#{component_id} is not in a collapsible card"
        assert not getattr(card, "open", None), f"#{component_id} starts open"
        assert isinstance(card.children[0], html.Summary)
