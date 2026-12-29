"""Fields are as wide as what they hold, and every control is one height.

bd ReEquity-3d0.9, defect D3. Measured in real Firefox at 1440px before the
fix: a 2-digit rolling-mean window rendered 1366px wide, a 4-digit token count
1388px, a one-word enum 1366px, a ticker picker 915px; at 760px nearly every
control was 97% of the page. Heights were 36/38/40/41/42px for one concept.

Two mechanisms produced that and both are checked here:

* Nothing told a field how wide its content is, so it took the whole grid
  cell. The layout builders now name it with a cap class (``field-num`` ...
  ``field-text``) on the control or a named wrapper (``control-symbol``).
* Dash 4 renders ``dcc.Input`` as a white ``.dash-input-container`` box with
  the ``<input>`` (and its className) inside. A cap on the ``<input>`` alone
  measured 120px inside a 1366px white box, so every cap class must also cap
  the container that holds it.

The layout is checked through Python, the stylesheet by parsing it: the bug
lives in their combination, so the test reads both.
"""

from __future__ import annotations

import re
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

pytestmark = pytest.mark.smoke

CSS_PATH = Path(__file__).resolve().parents[1] / "Live" / "assets" / "style.workstation.css"

# What each control holds -> the width token it must be capped at.
NUM, SM, MD, LG, TEXT = (
    "--field-max-num",
    "--field-max-sm",
    "--field-max-md",
    "--field-max-lg",
    "--field-max-text",
)
EXPECTED_CAPS: dict[str, str] = {
    # one ticker / one short enum
    "symbol-dropdown": MD,
    "watch-symbol-dropdown": MD,
    "timeframe-dropdown": SM,
    "watch-timeframe-dropdown": SM,
    "replay-speed": SM,
    "trends-transform": SM,
    "research-analyst-style": SM,
    "experiments-status-filter": SM,
    "experiments-row-limit": SM,
    "data-library-extension-filter": SM,
    "data-library-run-filter": SM,
    # numbers
    "trends-window": NUM,
    "strategy-ai-advisor-max-output": NUM,
    "research-analyst-max-output": NUM,
    "backtest-initial-cash": NUM,
    "backtest-quantity": NUM,
    "paper-starting-cash": NUM,
    "paper-order-qty": NUM,
    "experiments-symbol-filter": NUM,
    "data-library-limit-input": NUM,
    "main-autolab-theme-max-candidates": NUM,
    "main-autolab-holdout-pct": NUM,
    "main-autolab-review-max-orders": NUM,
    # pickers and short free text
    "strategy-ai-advisor-template": MD,
    "strategy-example-dropdown": MD,
    "experiments-strategy-filter": MD,
    "data-library-search-input": MD,
    # long single-line values
    "trends-series": LG,
    "newsroom-topic-input": LG,
    "main-autolab-theme-input": LG,
    "main-autolab-paper-review-candidate": LG,
    "experiments-run-select": LG,
    "experiments-run-artifact-select": LG,
    "data-library-artifact-select": LG,
    # prose stays wide
    "research-analyst-question": TEXT,
    "strategy-ai-advisor-prompt": TEXT,
    "strategy-ai-advisor-context": TEXT,
}

FIELD_CAP_CLASSES = ("field-num", "field-sm", "field-md", "field-lg", "field-text")


# --------------------------------------------------------------------------
# A small CSS reader: (media, selector list, declarations) for every rule.
# --------------------------------------------------------------------------


def css_rules(text: str) -> list[tuple[str, list[str], dict[str, str]]]:
    text = re.sub(r"/\*.*?\*/", "", text, flags=re.S)
    rules: list[tuple[str, list[str], dict[str, str]]] = []

    def parse(block: str, media: str) -> None:
        pos = 0
        while True:
            open_at = block.find("{", pos)
            if open_at < 0:
                return
            head = block[pos:open_at].strip()
            depth, i = 1, open_at + 1
            while depth:
                depth += {"{": 1, "}": -1}.get(block[i], 0)
                i += 1
            body = block[open_at + 1 : i - 1]
            if head.startswith("@media"):
                parse(body, head)
            elif not head.startswith("@"):
                decls = {}
                for part in body.split(";"):
                    if ":" in part:
                        key, value = part.split(":", 1)
                        decls[key.strip()] = value.strip()
                rules.append((media, [s.strip() for s in head.split(",")], decls))
            pos = i

    parse(text, "")
    return rules


def _max_width_token(rules, selector: str) -> str | None:
    found = None
    for media, selectors, decls in rules:
        if not media and selector in selectors and "max-width" in decls:
            found = decls["max-width"]
    match = re.fullmatch(r"var\((--[\w-]+)\)", found or "")
    return match.group(1) if match else None


# --------------------------------------------------------------------------
# Layout walking, keeping each component's ancestors.
# --------------------------------------------------------------------------


def _classes(node: Any) -> set[str]:
    return set((getattr(node, "className", None) or "").split())


def _walk(node: Any, ancestors: tuple = ()) -> Iterator[tuple[Any, tuple]]:
    if isinstance(node, (list, tuple)):
        for item in node:
            yield from _walk(item, ancestors)
        return
    if not hasattr(node, "to_plotly_json"):
        return
    yield node, ancestors
    children = getattr(node, "children", None)
    if children is not None:
        yield from _walk(children, (node, *ancestors))


def _layouts() -> list[Any]:
    from services.experiments.ui import build_experiments_layout
    from ui.auto_lab_ui import build_auto_lab_tab
    from ui.newsroom_ui import build_newsroom_tab
    from ui.tabs_ui import build_dashboard_tab, build_watch_tab
    from ui.trends_ui import build_trends_layout

    symbols = [{"label": "MSFT", "value": "MSFT"}]
    return [
        build_dashboard_tab(symbols, {"1 min": "1 min"}, "MSFT", "1 min"),
        build_watch_tab(symbols, "MSFT"),
        build_newsroom_tab(),
        build_trends_layout(),
        build_auto_lab_tab(),
        build_experiments_layout(),
    ]


@pytest.fixture(scope="module")
def rules():
    return css_rules(CSS_PATH.read_text(encoding="utf-8"))


@pytest.fixture(scope="module")
def components() -> dict[str, tuple[Any, tuple]]:
    found: dict[str, tuple[Any, tuple]] = {}
    for layout in _layouts():
        for node, ancestors in _walk(layout):
            component_id = getattr(node, "id", None)
            if isinstance(component_id, str):
                found[component_id] = (node, ancestors)
    return found


def test_every_cap_class_has_its_token_and_caps_the_dash_input_box(rules) -> None:
    for cls in FIELD_CAP_CLASSES:
        token = "--field-max-" + cls.removeprefix("field-")
        assert _max_width_token(rules, f".{cls}") == token, f".{cls} must cap at var({token})"
        assert _max_width_token(rules, f".dash-input-container:has(> .{cls})") == token, (
            f".{cls} on a dcc.Input caps only the <input>; the white "
            f".dash-input-container around it must be capped too"
        )


@pytest.mark.parametrize("component_id", sorted(EXPECTED_CAPS))
def test_field_is_capped_at_the_width_of_what_it_holds(component_id, rules, components) -> None:
    assert component_id in components, f"#{component_id} is not in any layout"
    node, ancestors = components[component_id]
    # The control itself, or the field wrapper around it (label + control).
    for candidate in (node, *ancestors[:2]):
        for cls in sorted(_classes(candidate)):
            token = _max_width_token(rules, f".{cls}")
            if token and token.startswith("--field-max-"):
                assert token == EXPECTED_CAPS[component_id], (
                    f"#{component_id} is capped by .{cls} at {token}, "
                    f"expected {EXPECTED_CAPS[component_id]}"
                )
                return
    pytest.fail(f"#{component_id} has no field width cap on itself or its field wrapper")


def test_one_control_height_with_no_scoped_override(rules) -> None:
    defined = [
        (selectors, decls["--control-h"]) for _, selectors, decls in rules if "--control-h" in decls
    ]
    assert defined == [([":root"], "34px")], (
        "--control-h must be defined once, on :root; a scoped override (Auto Lab "
        f"used 36px) gives one concept two heights: {defined}"
    )


def test_narrow_layout_does_not_stretch_chart_buttons(rules) -> None:
    for media, selectors, decls in rules:
        if "760px" in media and ".chart-control-row > button" in selectors and "flex" in decls:
            grow = decls["flex"].split()[0]
            assert grow == "0", (
                "at 760px .chart-control-row > button must not grow: flex "
                f"{decls['flex']!r} measured a 744px-wide Reset button"
            )
