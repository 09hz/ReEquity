"""The restyle must not take the keyboard focus ring or motion relief with it.

Why (bd ReEquity-3d0.8, step 4): a dark repaint is exactly the change that
drops ``outline`` "because it looked wrong on the new border colour", and the
Auto Lab progress bars animate. Both are accessibility floors, not styling
choices, so they are asserted rather than trusted:

* every interactive element keeps a **visible** focus ring on
  ``:focus-visible`` (an outline, not only a colour change);
* ``prefers-reduced-motion: reduce`` still turns transitions and animations
  off for everyone who asked the OS for that.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

STYLESHEET = Path(__file__).resolve().parents[1] / "Live" / "assets" / "style.workstation.css"


@pytest.fixture(scope="module")
def css() -> str:
    return STYLESHEET.read_text(encoding="utf-8")


@pytest.fixture(scope="module")
def rules(css: str) -> list[tuple[str, str]]:
    return re.findall(r"([^{}]+)\{([^{}]*)\}", css)


def _blocks_matching(rules, needle: str) -> list[str]:
    return [body for selector, body in rules if needle in selector]


def test_focus_visible_draws_a_real_outline(rules) -> None:
    blocks = _blocks_matching(rules, ":focus-visible")
    assert blocks, "no :focus-visible rule at all -- the keyboard ring is gone"
    joined = " ".join(blocks)
    assert "outline:" in joined, "the focus ring must be an outline, not a colour swap"
    assert "outline: none" not in joined
    assert "outline: 0" not in joined


def test_the_focus_ring_is_offset_so_it_is_not_eaten_by_the_border(rules) -> None:
    joined = " ".join(_blocks_matching(rules, ":focus-visible"))
    assert "outline-offset" in joined


@pytest.mark.parametrize(
    "element",
    ["button", "input", "textarea", "select", '[role="tab"]'],
)
def test_every_interactive_element_keeps_the_ring(rules, element: str) -> None:
    selectors = " ".join(selector for selector, _ in rules if ":focus-visible" in selector)
    assert f"{element}:focus-visible" in selectors, element


def test_nothing_removes_an_outline_on_focus(css: str) -> None:
    for selector, body in re.findall(r"([^{}]+)\{([^{}]*)\}", css):
        if ":focus" not in selector:
            continue
        normalised = body.replace(" ", "")
        assert "outline:none" not in normalised, selector
        assert "outline:0" not in normalised, selector


def test_reduced_motion_turns_transitions_and_animations_off(css: str) -> None:
    match = re.search(
        r"@media\s*\(\s*prefers-reduced-motion:\s*reduce\s*\)\s*\{(.*?)\}\s*\}",
        css,
        re.DOTALL,
    )
    assert match, "the prefers-reduced-motion block is gone"
    body = match.group(1)
    assert "transition: none" in body
    assert "animation: none" in body


def test_reduced_motion_applies_to_everything_including_pseudo_elements(css: str) -> None:
    match = re.search(
        r"@media\s*\(\s*prefers-reduced-motion:\s*reduce\s*\)\s*\{\s*([^{]*)\{",
        css,
    )
    assert match, "the prefers-reduced-motion block is gone"
    selector = match.group(1)
    assert "*" in selector
    assert "*::before" in selector
    assert "*::after" in selector
