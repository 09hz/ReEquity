"""Every card has padding: content never sits on the card border.

bd ReEquity-3d0.9. The full-length 1440px screenshots of the re-measure
showed cards with border, background and shadow but no padding, so titles,
fields and buttons sat on the border: every Auto Lab card, the Strategy Lab
Editor / Backtest / Help / AI Advisor panels, the Positions / Orders / Fills
cards, the Newsroom recommendation queue and the Macro Overlay safety strip.
"""

from __future__ import annotations

import pytest
from stylesheet import css_rules

pytestmark = pytest.mark.smoke

PADDED = (
    ".autolab-card",
    ".strategy-section-panel",
    ".strategy-ai-advisor-panel",
    ".paper-table-card",
    ".newsroom-recommendation-panel",
    ".macro-overlay-safety",
    ".research-analyst-response",
    ".macro-overlay-summary",
)


@pytest.fixture(scope="module")
def rules():
    return css_rules()


@pytest.mark.parametrize("selector", PADDED)
def test_card_has_padding(rules, selector) -> None:
    padding = [
        decls["padding"]
        for media, selectors, decls in rules
        if not media and selector in selectors and "padding" in decls
    ]
    assert padding and padding[-1] not in ("0", "0px"), f"{selector} has no padding"


def test_strategy_lab_panels_carry_the_padded_class() -> None:
    from ui.tabs_ui import build_watch_tab

    found = {}
    stack = [build_watch_tab([{"label": "MSFT", "value": "MSFT"}], "MSFT")]
    while stack:
        node = stack.pop()
        if isinstance(node, (list, tuple)):
            stack.extend(node)
            continue
        classes = set((getattr(node, "className", None) or "").split())
        for panel in ("strategy-editor-panel", "strategy-backtest-panel", "strategy-help-panel"):
            if panel in classes:
                found[panel] = "strategy-section-panel" in classes
        children = getattr(node, "children", None)
        if children is not None:
            stack.append(children)
    assert found == {
        "strategy-editor-panel": True,
        "strategy-backtest-panel": True,
        "strategy-help-panel": True,
    }
