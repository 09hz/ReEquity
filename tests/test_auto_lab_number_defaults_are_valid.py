"""Every Auto Lab number input's default is a value the browser accepts.

HTML number inputs are valid only at ``min + k * step``. The stylesheet paints
``.dash-input-element:invalid`` red, so a default that is off the step grid
renders as an error before the user has touched anything. Starting and target
cash did exactly that with min=1, step=100 (bd ReEquity-k4h, duplicate
ReEquity-aul).
"""

from __future__ import annotations

from decimal import Decimal

import pytest
from dash import dcc
from dash.development.base_component import Component

from ui.auto_lab_ui import build_auto_lab_tab


def _number_inputs():
    stack = [build_auto_lab_tab()]
    while stack:
        item = stack.pop()
        if isinstance(item, (list, tuple)):
            stack.extend(item)
        elif isinstance(item, Component):
            if isinstance(item, dcc.Input) and getattr(item, "type", None) == "number":
                yield item
            stack.append(getattr(item, "children", None))


INPUTS = sorted(_number_inputs(), key=lambda c: c.id)


def test_the_layout_has_number_inputs_to_check():
    ids = {c.id for c in INPUTS}
    assert {"main-autolab-initial-cash", "main-autolab-target-cash"} <= ids


@pytest.mark.parametrize("component", INPUTS, ids=[c.id for c in INPUTS])
def test_default_is_on_the_step_grid_and_in_range(component):
    value = getattr(component, "value", None)
    if value is None:
        return
    low, high = getattr(component, "min", None), getattr(component, "max", None)
    step = getattr(component, "step", None)
    assert low is None or value >= low, (component.id, value, low)
    assert high is None or value <= high, (component.id, value, high)
    if step in (None, "any"):
        return
    offset = Decimal(str(value)) - Decimal(str(low if low is not None else 0))
    assert offset % Decimal(str(step)) == 0, (
        f"{component.id}: default {value} is off the step grid min={low} step={step}, "
        "so the browser marks it :invalid"
    )
