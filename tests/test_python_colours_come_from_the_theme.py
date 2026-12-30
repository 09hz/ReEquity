"""No module but the theme decides a colour.

Why (bd ReEquity-3d0.8): the restyle found ~30 raw hex colours scattered
through the callbacks, the chart helpers and the Auto Lab launcher -- a green
candle was #22c55e in one file and #34d399 in another, and none of them moved
when the palette did. Every colour now comes from
``Live/ui/chart_theme.TOKENS``, which a second test keeps in step with the
stylesheet's ``:root``.

This test is the ratchet: a new ``#rrggbb`` anywhere under ``Live/`` outside
chart_theme fails it. ALLOWED lists the exceptions and why each one is one.
Adding to that list is a decision to be argued in review, not a fix.
"""

from __future__ import annotations

import re
from pathlib import Path

LIVE = Path(__file__).resolve().parents[1] / "Live"

#: The one module allowed to name a colour.
THEME = LIVE / "ui" / "chart_theme.py"

#: path -> why a literal colour still lives there.
ALLOWED: dict[str, str] = {
    # The strategy language lets a script write `bgcolor bullMarket
    # color="green"`, and this maps those words to 8-12% background shading.
    # It is a language feature, not app chrome, and core/ must not import
    # ui/ (the dependency direction in CLAUDE.md), so it cannot read TOKENS.
    "core/StrategyEngine.py": "strategy-language colour words -> translucent regime shading",
}

HEX = re.compile(r"#[0-9a-fA-F]{6}\b")
RGB = re.compile(r"rgba?\(\s*\d+\s*,")


def _python_files() -> list[Path]:
    return [
        path
        for path in sorted(LIVE.rglob("*.py"))
        if path != THEME
        and "docs" not in path.parts
        and not path.name.startswith("test_")
        and "self_test" not in path.name
    ]


def test_no_module_outside_the_theme_names_a_hex_colour() -> None:
    offenders: dict[str, list[str]] = {}
    for path in _python_files():
        key = str(path.relative_to(LIVE))
        if key in ALLOWED:
            continue
        found = HEX.findall(path.read_text(encoding="utf-8"))
        if found:
            offenders[key] = found
    assert not offenders, (
        "raw hex colours outside Live/ui/chart_theme.py: "
        f"{offenders}. Use a TOKENS entry, or justify the file in ALLOWED."
    )


def test_no_module_outside_the_theme_names_an_rgb_colour() -> None:
    offenders: dict[str, int] = {}
    for path in _python_files():
        key = str(path.relative_to(LIVE))
        if key in ALLOWED:
            continue
        count = len(RGB.findall(path.read_text(encoding="utf-8")))
        if count:
            offenders[key] = count
    assert not offenders, f"raw rgb()/rgba() colours outside the theme: {offenders}"


def test_every_allowed_file_still_exists_and_still_needs_the_exception() -> None:
    """A ratchet that outlives its exceptions stops being a ratchet."""
    for key, reason in ALLOWED.items():
        path = LIVE / key
        assert path.exists(), f"{key} is in ALLOWED but no longer exists"
        assert reason, f"{key} needs a reason"
        text = path.read_text(encoding="utf-8")
        assert HEX.search(text) or RGB.search(text), (
            f"{key} no longer declares a colour -- drop it from ALLOWED"
        )


def test_the_theme_exposes_what_the_call_sites_need() -> None:
    import sys

    sys.path.insert(0, str(LIVE))
    from ui.chart_theme import REFERENCE_LINE, SERIES_COLORS, SIGNED_LINE, TOKENS

    assert SIGNED_LINE[True] == TOKENS["--positive-text"]
    assert SIGNED_LINE[False] == TOKENS["--negative-text"]
    assert REFERENCE_LINE == TOKENS["--muted-strong"]
    assert len(SERIES_COLORS) == len(set(SERIES_COLORS)) == 8
