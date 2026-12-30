"""A figure's sign is written, not only coloured (bd ReEquity-3d0.8).

Why: the restyle paints gains green and losses red. Colour alone is not a
signal -- roughly 1 in 12 men cannot separate those two hues, and a trading
workspace that says "down" only in red says nothing to them. So every signed
figure that ``Live/ui/figures.py`` renders carries a ``+``/``-`` (or
accounting parentheses) in the text as well as the colour class.

The other two defects this guards are specific mistakes that are easy to make
at a call site: wrapping an *already formatted* string a second time, and
printing a metric no run produced as ``0.00`` or ``+nan``.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from ui.figures import (
    BLANK,
    FIGURE_CLASS,
    NEGATIVE_CLASS,
    POSITIVE_CLASS,
    accounting,
    figure_class,
    is_number,
    plain,
    signed,
    signed_figure,
)

STYLESHEET = Path(__file__).resolve().parents[1] / "Live" / "assets" / "style.workstation.css"


# ---------------------------------------------------------------------------
# The sign is always written
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        (1234.5, "+1,234.50"),
        (-1234.5, "-1,234.50"),
        (0, "+0.00"),
        (0.004, "+0.00"),
        (-0.004, "-0.00"),
    ],
)
def test_a_signed_figure_always_carries_its_sign(value, expected) -> None:
    assert signed(value) == expected


def test_every_signed_figure_starts_with_a_sign_character() -> None:
    for value in (-1e9, -1.0, -0.5, 0.0, 0.5, 1.0, 1e9):
        assert signed(value)[0] in "+-", signed(value)


def test_the_sign_survives_a_prefix_so_currency_never_hides_it() -> None:
    # "$-12.00" would read as a price; the sign leads.
    assert signed(-12, prefix="$") == "-$12.00"
    assert signed(12, prefix="$") == "+$12.00"


def test_a_suffix_rides_after_the_digits() -> None:
    assert signed(-3.5, suffix="%") == "-3.50%"


def test_colour_is_a_second_signal_on_top_of_the_written_sign() -> None:
    element = signed_figure(-4.25, prefix="$")
    assert element.children == "-$4.25"
    assert NEGATIVE_CLASS in element.className
    assert FIGURE_CLASS in element.className


# ---------------------------------------------------------------------------
# Accounting parentheses: raw numbers only
# ---------------------------------------------------------------------------


def test_accounting_parenthesises_only_the_negative() -> None:
    assert accounting(1234.5) == "1,234.50"
    assert accounting(-1234.5) == "(1,234.50)"
    assert accounting(0) == "0.00"


def test_accounting_keeps_the_currency_inside_the_parentheses() -> None:
    assert accounting(-20, prefix="$") == "($20.00)"


@pytest.mark.parametrize(
    "already_formatted",
    ["(1,234.50)", "$1,234.56", "-12.00%", "+0.00", "1,234.50", "n/a"],
)
def test_an_already_formatted_string_is_never_formatted_again(already_formatted) -> None:
    assert accounting(already_formatted) == already_formatted
    assert signed(already_formatted) == already_formatted
    assert plain(already_formatted) == already_formatted


def test_double_wrapping_a_loss_is_impossible() -> None:
    once = accounting(-1234.5, prefix="$")
    assert accounting(once) == once == "($1,234.50)"


# ---------------------------------------------------------------------------
# Nothing is not zero
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("missing", [None, "", float("nan"), float("inf"), float("-inf")])
def test_a_figure_that_does_not_exist_is_blank_and_never_a_zero(missing) -> None:
    for render in (plain, signed, accounting):
        written = render(missing)
        assert written == BLANK, (render.__name__, written)
        assert "0" not in written
        assert "nan" not in written.lower()
        assert "inf" not in written.lower()


@pytest.mark.parametrize("missing", [None, "", float("nan")])
def test_a_missing_figure_gets_no_sign_colour(missing) -> None:
    classes = figure_class(missing).split()
    assert classes == [FIGURE_CLASS]


def test_a_boolean_is_a_flag_and_not_a_figure() -> None:
    assert not is_number(True)
    assert signed(True) == "True"


# ---------------------------------------------------------------------------
# The colour class
# ---------------------------------------------------------------------------


def test_the_sign_colour_follows_the_sign() -> None:
    assert POSITIVE_CLASS in figure_class(1)
    assert NEGATIVE_CLASS in figure_class(-1)


def test_zero_is_neither_a_gain_nor_a_loss() -> None:
    classes = figure_class(0.0).split()
    assert POSITIVE_CLASS not in classes
    assert NEGATIVE_CLASS not in classes


def test_every_figure_carries_the_alignment_class() -> None:
    for value in (-1, 0, 1, None, "n/a"):
        assert figure_class(value).split()[0] == FIGURE_CLASS


def test_an_extra_class_is_kept_so_existing_styling_survives() -> None:
    classes = figure_class(-1, extra="analytics-value").split()
    assert classes == [FIGURE_CLASS, "analytics-value", NEGATIVE_CLASS]


# ---------------------------------------------------------------------------
# The classes exist in the stylesheet
# ---------------------------------------------------------------------------


def test_the_stylesheet_defines_every_class_this_module_emits() -> None:
    css = STYLESHEET.read_text(encoding="utf-8")
    for name in (FIGURE_CLASS, POSITIVE_CLASS, NEGATIVE_CLASS):
        assert f".{name}" in css, f"figures.py emits .{name} but no rule styles it"


def test_the_figure_cell_is_mono_with_tabular_digits() -> None:
    css = STYLESHEET.read_text(encoding="utf-8")
    rules = [
        block
        for selector, block in re.findall(r"([^{}]+)\{([^{}]*)\}", css)
        if f".{FIGURE_CLASS}" in selector
    ]
    joined = " ".join(rules)
    assert "tabular-nums" in joined, "a column of figures must use tabular digits"
    assert "var(--mono)" in joined, "figures use the mono face, not the body face"


def test_a_figure_in_a_table_column_lines_up_on_the_right() -> None:
    css = STYLESHEET.read_text(encoding="utf-8")
    aligned = [
        selector
        for selector, block in re.findall(r"([^{}]+)\{([^{}]*)\}", css)
        if f".{FIGURE_CLASS}" in selector and "text-align: right" in block
    ]
    assert aligned, "a figure column must be right-aligned"
    joined = " ".join(aligned)
    assert f"td.{FIGURE_CLASS}" in joined and f"th.{FIGURE_CLASS}" in joined


def test_the_card_and_quote_slots_use_tabular_digits_too() -> None:
    # A card value is not in a column, so it is not right-aligned -- but the
    # digits still have to be the same width as the card beside it.
    css = STYLESHEET.read_text(encoding="utf-8")
    tabular = " ".join(
        selector
        for selector, block in re.findall(r"([^{}]+)\{([^{}]*)\}", css)
        if "tabular-nums" in block
    )
    for slot in (".analytics-value", ".paper-summary-value", ".stat-value", ".metric-price"):
        assert slot in tabular, slot


def test_the_sign_colours_come_from_the_aa_safe_text_tokens() -> None:
    css = STYLESHEET.read_text(encoding="utf-8")
    assert f".{POSITIVE_CLASS} {{ color: var(--positive-text); }}" in css
    assert f".{NEGATIVE_CLASS} {{ color: var(--negative-text); }}" in css
