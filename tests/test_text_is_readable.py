"""No readable text under 12px; the status line meets WCAG AA contrast.

bd ReEquity-3d0.9, defect D6. Measured in real Firefox before the layout
pass: 16 nodes of 10px text on the Newsroom alone, every field label and
table header at 11px (``--fs-sm: 11px``), and ``#load-status-text`` in
``--muted`` #898989 at 11px on the #08080b panel.

The rule now: 12px is the floor for anything a user reads (labels, table
headers, status lines, metadata). Only pills and badges - a word or two in
capitals inside a border - may use ``--fs-xs`` (11px).
"""

from __future__ import annotations

import re

import pytest
from stylesheet import css_rules, declarations, resolve, root_tokens

pytestmark = pytest.mark.smoke

PILL = re.compile(r"(pill|badge)")


@pytest.fixture(scope="module")
def rules():
    return css_rules()


def _px(value: str) -> float | None:
    match = re.fullmatch(r"([\d.]+)px(?:\s*!important)?", value.strip())
    return float(match.group(1)) if match else None


def test_readable_text_tokens_floor_at_12px(rules) -> None:
    tokens = root_tokens(rules)
    readable, pill = _px(tokens["--fs-sm"]), _px(tokens["--fs-xs"])
    assert readable is not None and readable >= 12, "--fs-sm is the readable floor"
    assert pill is not None and pill >= 11, "--fs-xs is for pills and badges"


def test_only_pills_and_badges_go_below_12px(rules) -> None:
    tokens = root_tokens(rules)
    offenders = []
    checked = 0
    for media, selectors, decls in rules:
        if "font-size" not in decls:
            continue
        size = _px(resolve(decls["font-size"], tokens))
        if size is None:
            continue
        checked += 1
        if size < 12:
            readable = [s for s in selectors if not PILL.search(s)]
            if readable or size < 11:
                offenders.append(f"{media or 'all'} {', '.join(selectors)}: {size:g}px")
    assert checked > 20, "the parser found almost no font sizes"
    assert not offenders, (
        "readable text below 12px (only pill/badge selectors may use 11px):\n  "
        + "\n  ".join(offenders)
    )


def test_labels_table_headers_and_status_lines_are_readable(rules) -> None:
    tokens = root_tokens(rules)
    for selector in (
        "label:where(:not(.dash-options-list-option))",
        ".autolab-label",
        ".newsroom-label",
        ".experiments-table th",
        ".paper-table th",
        ".data-library-table-markdown th",
        ".data-library-preview th",
        ".status-text",
        ".stat-tile-label",
        ".paper-summary-label",
        ".experiments-count-label",
        ".research-analyst-source-meta",
        ".newsroom-source-link",
        ".autolab-progress-message",
    ):
        size = declarations(rules, selector).get("font-size")
        assert size, f"{selector} has no font-size of its own"
        pixels = _px(resolve(size, tokens))
        assert pixels is not None and pixels >= 12, f"{selector} is {size}"


def _luminance(hex_color: str) -> float:
    hex_color = hex_color.lstrip("#")
    channels = [int(hex_color[i : i + 2], 16) / 255 for i in (0, 2, 4)]
    linear = [c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4 for c in channels]
    return 0.2126 * linear[0] + 0.7152 * linear[1] + 0.0722 * linear[2]


def _contrast(a: str, b: str) -> float:
    la, lb = sorted((_luminance(a), _luminance(b)), reverse=True)
    return (la + 0.05) / (lb + 0.05)


def test_status_text_meets_wcag_aa_on_the_panel(rules) -> None:
    tokens = root_tokens(rules)
    colors = [
        resolve(decls["color"], tokens)
        for media, selectors, decls in rules
        if not media and ".status-text" in selectors and "color" in decls
    ]
    assert len(colors) == 1, (
        f".status-text must get its colour from ONE rule, found {colors}: two rules "
        "means the order of the sheet decides whether it is readable"
    )
    for background in ("--surface", "--bg"):
        ratio = _contrast(colors[0], tokens[background])
        assert ratio >= 4.5, f".status-text {colors[0]} on {background} is {ratio:.2f}:1"
