"""Auto Lab capital inputs are clamped to a usable range, never trusted raw.

Starting cash and target cash come from free-text number inputs in the Auto
Lab tab and from the runner CLIs. A zero, NaN or infinite value must fall back
to the previous (or default) amount with a warning, an out-of-range value must
be clamped, and the runners must report the fallback before doing any work.
"""

from __future__ import annotations

import math
import os
import subprocess
import sys
from pathlib import Path

import pytest
from dash import dcc, html
from dash.development.base_component import Component

from services.ai.auto_lab_orchestrator.capital_controls import (
    MAX_CAPITAL,
    MIN_CAPITAL,
    normalize_capital_with_warnings,
)

ORCHESTRATOR_DIR = (
    Path(__file__).resolve().parent.parent / "Live" / "services" / "ai" / "auto_lab_orchestrator"
)

PREVIOUS = {
    "initial_cash": 5000,
    "target_cash": 10000,
    "cash_exposure_pct": 90,
    "sizing_mode": "percent_cash_exposure",
}


def test_zero_and_nan_keep_the_previous_amounts_with_one_warning_each():
    capital, warnings = normalize_capital_with_warnings(
        initial_cash=0, target_cash=math.nan, previous=PREVIOUS
    )
    assert (capital.initial_cash, capital.target_cash) == (5000, 10000)
    assert len(warnings) == 2, warnings


def test_amounts_above_the_maximum_are_capped_and_infinity_is_ignored():
    capital, warnings = normalize_capital_with_warnings(
        initial_cash=MAX_CAPITAL + 1, target_cash=math.inf, previous=PREVIOUS
    )
    assert capital.initial_cash == MAX_CAPITAL
    assert capital.target_cash == 10000
    assert any("capped" in warning for warning in warnings), warnings


def test_a_positive_amount_below_the_minimum_is_raised_to_it():
    capital, _ = normalize_capital_with_warnings(initial_cash=0.5, target_cash=2)
    assert capital.initial_cash == MIN_CAPITAL


def _parent_of(root, component_id):
    """The Div that wraps the component with ``component_id`` (holds its Label)."""
    stack = [(root, None)]
    while stack:
        item, parent = stack.pop()
        if isinstance(item, (list, tuple)):
            stack.extend((child, parent) for child in item)
            continue
        if not isinstance(item, Component):
            continue
        if getattr(item, "id", None) == component_id:
            return item, parent
        children = getattr(item, "children", None)
        if children is not None:
            stack.append((children, item))
    raise AssertionError(f"{component_id} is not in the Auto Lab layout")


@pytest.mark.parametrize(
    ("component_id", "label", "default"),
    [
        ("main-autolab-initial-cash", "Starting cash", 12000),
        ("main-autolab-target-cash", "Target cash", 24000),
    ],
)
def test_the_capital_inputs_offer_the_same_range_the_normalizer_enforces(
    component_id, label, default
):
    from ui.auto_lab_ui import build_auto_lab_tab

    component, parent = _parent_of(build_auto_lab_tab(), component_id)
    assert isinstance(component, dcc.Input)
    assert (component.value, component.min, component.max, component.step) == (
        default,
        MIN_CAPITAL,
        MAX_CAPITAL,
        # Was 100, which pinned the defect: with min=1 the browser's step base
        # made 12000/24000 :invalid (bd ReEquity-k4h). Validity of the default
        # is asserted for every number input in test_auto_lab_number_defaults_are_valid.py.
        "any",
    )
    labels = [c.children for c in parent.children if isinstance(c, html.Label)]
    assert labels == [label]


@pytest.mark.parametrize(
    ("runner", "extra_args"),
    [
        ("universe_runner.py", []),
        ("walk_forward_runner.py", ["--no-universe-packet"]),
    ],
)
def test_the_runner_cli_reports_ignored_capital_and_rejects_an_empty_universe(
    runner, extra_args, tmp_path
):
    # Empty --symbols makes both runners return 2 during argument validation,
    # before any run directory under Live/data is created. Verified with
    # `git status --ignored` before and after; PYTHONDONTWRITEBYTECODE keeps
    # the child from writing __pycache__ into the tree.
    env = {**os.environ, "PYTHONDONTWRITEBYTECODE": "1"}
    result = subprocess.run(
        [
            sys.executable,
            str(ORCHESTRATOR_DIR / runner),
            "--symbols=",
            "--initial-cash",
            "not-a-number",
            "--target-equity",
            "also-invalid",
            *extra_args,
        ],
        cwd=str(tmp_path),
        env=env,
        text=True,
        capture_output=True,
        timeout=60,
    )
    assert result.returncode == 2, result.stdout + result.stderr
    assert "Starting cash was ignored; keeping $12,000.00." in result.stdout
    assert "Target cash was ignored; keeping $24,000.00." in result.stdout
