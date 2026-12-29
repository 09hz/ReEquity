"""The panels that print signed numbers actually use the figure helpers.

Why (bd ReEquity-3d0.8): ``Live/ui/figures.py`` can be perfect and still buy
nothing if a panel keeps its own ``f"{x:+.2f}"``. These tests read the
rendered components, not the source, and assert the three properties at the
call sites that print direction: the quote strip, the macro-overlay
comparison table, and the Auto Lab candidate table.
"""

from __future__ import annotations

from datetime import datetime
from types import SimpleNamespace

from callbacks_common import _build_metrics_strip
from services.research.macro_overlay.ui_callbacks import _build_table
from ui.auto_lab_ui import theme_candidate_row
from ui.figures import BLANK, FIGURE_CLASS, NEGATIVE_CLASS, POSITIVE_CLASS


def _text(node) -> str:
    """Flatten a Dash component tree to the text it shows."""
    children = getattr(node, "children", node)
    if isinstance(children, str):
        return children
    if isinstance(children, (list, tuple)):
        return " ".join(_text(child) for child in children)
    if children is None:
        return ""
    if hasattr(children, "children"):
        return _text(children)
    return str(children)


# ---------------------------------------------------------------------------
# Quote strip (dashboard + watch header)
# ---------------------------------------------------------------------------


def _strip(last: float, open_: float):
    return _build_metrics_strip("MSFT", "Microsoft", last, open_, datetime(2026, 12, 29, 9, 30))


def test_a_falling_quote_says_minus_as_well_as_red() -> None:
    change_cell = _strip(99.0, 100.0)[1]
    assert _text(change_cell).startswith("-1.00")
    assert "-1.00%" in _text(change_cell)
    assert NEGATIVE_CLASS in change_cell.className


def test_a_rising_quote_says_plus_as_well_as_green() -> None:
    change_cell = _strip(101.0, 100.0)[1]
    assert _text(change_cell).startswith("+1.00")
    assert "+1.00%" in _text(change_cell)
    assert POSITIVE_CLASS in change_cell.className


def test_the_quote_price_itself_is_unsigned_and_aligned() -> None:
    price_cell = _strip(101.0, 100.0)[0]
    assert _text(price_cell) == "101.00 USD"


def test_the_quote_change_keeps_its_old_metric_class_so_styling_survives() -> None:
    assert "metric-negative" in _strip(99.0, 100.0)[1].className
    assert "metric-positive" in _strip(101.0, 100.0)[1].className


# ---------------------------------------------------------------------------
# Macro overlay comparison table
# ---------------------------------------------------------------------------


def _macro_row(**overrides):
    row = {
        "hypothesis_id": "H1",
        "symbol": "MSFT",
        "lookback": 60,
        "holding_days": 5,
        "baseline_return_pct": 1.5,
        "macro_return_pct": -2.25,
        "return_delta": -3.75,
        "baseline_max_drawdown_pct": -4.0,
        "macro_max_drawdown_pct": -1.0,
        "baseline_trades": 7,
        "macro_trades": 3,
    }
    row.update(overrides)
    return row


def test_every_return_and_drawdown_cell_in_the_macro_table_carries_a_sign() -> None:
    table = _build_table([_macro_row()])
    cells = table.children[1].children[0].children
    signed_cells = [cells[index] for index in (5, 6, 7, 8, 9)]
    for cell in signed_cells:
        assert _text(cell)[0] in "+-", _text(cell)


def test_the_macro_table_colours_agree_with_the_written_signs() -> None:
    table = _build_table([_macro_row()])
    cells = table.children[1].children[0].children
    assert POSITIVE_CLASS in cells[5].className  # baseline return +1.5000
    assert NEGATIVE_CLASS in cells[6].className  # macro return -2.2500
    assert NEGATIVE_CLASS in cells[7].className  # delta -3.7500


def test_the_macro_tables_index_and_count_columns_are_aligned_not_coloured() -> None:
    table = _build_table([_macro_row()])
    cells = table.children[1].children[0].children
    for index in (0, 3, 4, 10):
        classes = cells[index].className.split()
        assert classes == [FIGURE_CLASS], (index, classes)


# ---------------------------------------------------------------------------
# Auto Lab candidate table
# ---------------------------------------------------------------------------


def _candidate(**metrics):
    return SimpleNamespace(
        candidate=SimpleNamespace(name="ema-cross", family="trend"),
        status="survivor",
        score=81,
        rejection_reasons=[],
        aggregate_metrics=metrics,
    )


def test_an_auto_lab_candidates_return_and_drawdown_carry_signs() -> None:
    row = theme_candidate_row(_candidate(avg_total_return=12.5, worst_drawdown=-8.25))
    assert _text(row.children[5]) == "+12.50"
    assert POSITIVE_CLASS in row.children[5].className
    assert _text(row.children[6]) == "-8.25"
    assert NEGATIVE_CLASS in row.children[6].className


def test_a_metric_the_run_never_produced_is_blank_not_a_zero() -> None:
    row = theme_candidate_row(_candidate())
    for cell in (row.children[5], row.children[6]):
        assert _text(cell) == BLANK
        assert POSITIVE_CLASS not in cell.className
        assert NEGATIVE_CLASS not in cell.className
