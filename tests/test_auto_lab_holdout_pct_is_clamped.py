"""The final untouched holdout share is always between 5% and 50%.

The callback normalizes whatever the holdout input sends before it reaches the
walk-forward runner, and the input itself offers exactly that range.
"""

from __future__ import annotations

import pytest
from dash.development.base_component import Component

from services.ai.auto_lab_orchestrator.auto_lab_main_callbacks import _normalize_holdout_pct


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        (None, 20),
        ("invalid", 20),
        (1, 5),
        (55, 50),
        ("25", 25),
    ],
)
def test_the_holdout_pct_is_defaulted_and_clamped(raw, expected):
    assert _normalize_holdout_pct(raw) == expected


def test_the_holdout_input_offers_the_clamped_range_with_the_default_selected():
    from ui.auto_lab_ui import build_auto_lab_tab

    stack = [build_auto_lab_tab()]
    holdout = None
    while stack and holdout is None:
        item = stack.pop()
        if isinstance(item, (list, tuple)):
            stack.extend(item)
        elif isinstance(item, Component):
            if getattr(item, "id", None) == "main-autolab-holdout-pct":
                holdout = item
            stack.append(getattr(item, "children", None))
    assert holdout is not None, "main-autolab-holdout-pct is not in the Auto Lab layout"
    assert (holdout.value, holdout.min, holdout.max, holdout.step) == (20, 5, 50, 5)
    assert holdout.value == _normalize_holdout_pct(None)
