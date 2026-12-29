"""How a number is written on screen (bd ReEquity-3d0.8).

One module, because a figure has three properties and every panel used to
decide them for itself:

* **Sign is never colour alone.** A red number is unreadable as "negative" to
  anyone who cannot separate red from green, and the app prints P&L, returns
  and drawdown in both. Every signed figure therefore carries a `+`/`-`
  (``signed``) or accounting parentheses (``accounting``) as well as the
  class that colours it.
* **Accounting parentheses are for raw numbers only.** ``accounting`` takes a
  number. Hand it a string and it hands the string back untouched: the one
  defect this module exists to prevent is an already-formatted "(1,234.56)"
  being wrapped a second time. A figure that does not exist (``None``, ``""``,
  NaN from a metric no run produced) is written ``--``, never ``0.00``.
* **Figures line up.** The ``figure-cell`` class (style.workstation.css) is
  the mono, tabular-nums, right-aligned cell; ``figure_class`` returns it
  together with the sign colour.

Positive/negative colours come from --positive-text / --negative-text, the
AA-safe shades, never from the fills.
"""

from __future__ import annotations

import math
from typing import Any

from dash import html

#: Right-aligned, mono, tabular figures. Styled in style.workstation.css.
FIGURE_CLASS = "figure-cell"
POSITIVE_CLASS = "figure-positive"
NEGATIVE_CLASS = "figure-negative"


#: What a missing or unrepresentable figure is written as.
BLANK = "--"


def is_number(value: Any) -> bool:
    """True for a raw number this module may format.

    ``bool`` is not one: ``True`` is a flag, and "+1" is not how a flag reads.
    NaN and infinity are not either: a metric no run produced must not come
    out as "+nan", so they are blanked like ``None``.
    """
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return False
    return math.isfinite(float(value))


def _digits(value: float, decimals: int) -> str:
    return f"{value:,.{decimals}f}"


def _passthrough(value: Any) -> str:
    """What a non-number is written as.

    An already-formatted string is handed back **unchanged** -- re-formatting
    one is the defect this module exists to prevent. Nothing at all (``None``,
    the empty string, NaN from a metric no run produced) is written ``--``,
    never "0.00", because a figure that does not exist is not a zero.
    """
    if value is None or value == "":
        return BLANK
    if isinstance(value, float) and not math.isfinite(value):
        return BLANK
    return str(value)


def plain(value: Any, *, decimals: int = 2, prefix: str = "", suffix: str = "") -> str:
    """An unsigned figure: ``1,234.56``. A non-number passes through."""
    if not is_number(value):
        return _passthrough(value)
    return f"{prefix}{_digits(float(value), decimals)}{suffix}"


def signed(value: Any, *, decimals: int = 2, prefix: str = "", suffix: str = "") -> str:
    """A signed figure: ``+1,234.56`` / ``-1,234.56``.

    For a change, a return, a delta -- anything whose direction is the point.
    The sign is always written, so colour is a second signal and not the only
    one. A non-number passes through unformatted.
    """
    if not is_number(value):
        return _passthrough(value)
    number = float(value)
    sign = "-" if number < 0 else "+"
    return f"{sign}{prefix}{_digits(abs(number), decimals)}{suffix}"


def accounting(value: Any, *, decimals: int = 2, prefix: str = "", suffix: str = "") -> str:
    """A figure in accounting form: ``1,234.56`` / ``(1,234.56)``.

    For a money column, where parentheses are what a reader of statements
    expects. A string is returned unchanged -- never re-format a figure that
    has already been formatted.
    """
    if not is_number(value):
        return _passthrough(value)
    number = float(value)
    body = f"{prefix}{_digits(abs(number), decimals)}{suffix}"
    return f"({body})" if number < 0 else body


def figure_class(value: Any, *, extra: str = "") -> str:
    """``figure-cell`` plus the sign colour, for the element holding ``value``.

    Zero is neither: it gets no colour, because "+0.00" in green reads as a
    gain that did not happen.
    """
    classes = [FIGURE_CLASS]
    if extra:
        classes.append(extra)
    if is_number(value):
        number = float(value)
        if number > 0:
            classes.append(POSITIVE_CLASS)
        elif number < 0:
            classes.append(NEGATIVE_CLASS)
    return " ".join(classes)


def signed_figure(
    value: Any,
    *,
    decimals: int = 2,
    prefix: str = "",
    suffix: str = "",
    extra: str = "",
) -> html.Span:
    """The signed figure and its colour in one element."""
    return html.Span(
        signed(value, decimals=decimals, prefix=prefix, suffix=suffix),
        className=figure_class(value, extra=extra),
    )
