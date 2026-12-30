"""Every colour pair the theme puts on screen clears WCAG AA.

Why a test and not a comment in the stylesheet (bd ReEquity-3d0.8): the dark
terminal palette has two steps of each accent -- #059669 is a FILL and
#34D399 is its small-text sibling -- and the only thing stopping the next
change from colouring 12px text with the fill is an assertion. The ratios in
the stylesheet's palette comment are the numbers this test computes.

AA is 4.5:1 for small text, 3:1 for large text (>=18.66px bold / 24px) and for
graphical objects such as borders, bars and control outlines.
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))

from stylesheet import css_rules, root_tokens  # noqa: E402

AA_SMALL = 4.5
AA_LARGE = 3.0

#: (foreground token, background token) pairs that carry SMALL text.
SMALL_TEXT_PAIRS = [
    (fg, bg)
    for bg in ("--bg", "--surface", "--surface-2", "--surface-3", "--surface-hover")
    for fg in (
        "--ink",
        "--ink-2",
        "--muted",
        "--muted-strong",
        "--positive-text",
        "--negative-text",
        "--warning",
        "--warning-text",
        "--info-text",
    )
]

#: Reversed pairs: dark ink on an accent fill.
REVERSED_SMALL_TEXT_PAIRS = [
    ("--action-ink", "--action-bg"),
    ("--header-ink", "--header-bg"),
    ("--control-ink", "--surface-input"),
]

#: Graphical objects: borders, bars, fills. 3:1 against what they sit on.
NON_TEXT_PAIRS = [
    ("--positive", "--bg"),
    ("--positive", "--surface"),
    ("--positive", "--surface-2"),
    ("--negative", "--bg"),
    ("--negative", "--surface"),
    ("--negative", "--surface-2"),
    ("--warning", "--bg"),
    ("--warning", "--surface"),
    ("--warning", "--surface-2"),
    ("--accent", "--surface"),
    ("--accent", "--surface-2"),
    ("--line-strong", "--bg"),
    ("--line-strong", "--surface"),
    ("--line-strong", "--surface-2"),
]


def relative_luminance(hex_colour: str) -> float:
    value = hex_colour.strip().lstrip("#")
    if len(value) == 3:
        value = "".join(ch * 2 for ch in value)
    channels = [int(value[i : i + 2], 16) / 255 for i in (0, 2, 4)]
    linear = [c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4 for c in channels]
    return 0.2126 * linear[0] + 0.7152 * linear[1] + 0.0722 * linear[2]


def contrast_ratio(foreground: str, background: str) -> float:
    a, b = relative_luminance(foreground), relative_luminance(background)
    high, low = max(a, b), min(a, b)
    return (high + 0.05) / (low + 0.05)


@pytest.fixture(scope="module")
def tokens() -> dict[str, str]:
    return root_tokens(css_rules())


def test_the_contrast_helper_matches_known_wcag_values() -> None:
    assert contrast_ratio("#ffffff", "#000000") == pytest.approx(21.0, abs=0.01)
    assert contrast_ratio("#000000", "#000000") == pytest.approx(1.0, abs=0.01)
    # The published ratio for #767676 on white, WCAG's own borderline example.
    assert contrast_ratio("#767676", "#ffffff") == pytest.approx(4.54, abs=0.02)


@pytest.mark.parametrize(("foreground", "background"), SMALL_TEXT_PAIRS)
def test_small_text_tokens_clear_aa(tokens, foreground: str, background: str) -> None:
    ratio = contrast_ratio(tokens[foreground], tokens[background])
    assert ratio >= AA_SMALL, (
        f"{foreground} ({tokens[foreground]}) on {background} ({tokens[background]}) "
        f"is {ratio:.2f}:1, under AA's {AA_SMALL}:1 for small text"
    )


@pytest.mark.parametrize(("foreground", "background"), REVERSED_SMALL_TEXT_PAIRS)
def test_ink_on_accent_fills_clears_aa(tokens, foreground: str, background: str) -> None:
    ratio = contrast_ratio(tokens[foreground], tokens[background])
    assert ratio >= AA_SMALL, (
        f"{foreground} on {background} is {ratio:.2f}:1, under AA's {AA_SMALL}:1"
    )


@pytest.mark.parametrize(("foreground", "background"), NON_TEXT_PAIRS)
def test_fills_and_borders_clear_the_non_text_bar(tokens, foreground: str, background: str) -> None:
    ratio = contrast_ratio(tokens[foreground], tokens[background])
    assert ratio >= AA_LARGE, (
        f"{foreground} ({tokens[foreground]}) on {background} ({tokens[background]}) "
        f"is {ratio:.2f}:1, under AA's {AA_LARGE}:1 for a graphical object"
    )


def test_the_fill_shades_are_not_used_for_small_text(tokens) -> None:
    """The reason the -text siblings exist: the raw palette fails as text."""
    for fill in ("--positive", "--negative", "--info"):
        assert contrast_ratio(tokens[fill], tokens["--surface-2"]) < AA_SMALL
        sibling = tokens[f"{fill}-text"]
        assert contrast_ratio(sibling, tokens["--surface-2"]) >= AA_SMALL


def test_every_accent_fill_has_a_small_text_sibling(tokens) -> None:
    for fill in ("--positive", "--negative", "--warning", "--info"):
        assert f"{fill}-text" in tokens, f"{fill} has no AA-safe small-text shade"


def test_the_stylesheet_declares_no_colour_outside_the_tokens() -> None:
    """A raw hex in a rule is a colour that escaped the palette."""
    import re

    text = Path(__file__).resolve().parents[1] / "Live" / "assets" / "style.workstation.css"
    body = re.sub(r"/\*.*?\*/", "", text.read_text(encoding="utf-8"), flags=re.S)
    root_end = body.index("}", body.index(":root"))
    outside_root = body[root_end:]
    assert not re.findall(r"#[0-9a-fA-F]{3,8}\b", outside_root), (
        "hex colours outside :root -- declare a token instead"
    )
