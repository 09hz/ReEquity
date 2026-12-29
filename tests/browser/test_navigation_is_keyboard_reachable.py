"""The navigation is reachable and usable from the keyboard (bd ReEquity-fmx).

Dash 4.5 renders dcc.Tabs as plain divs: no role, no tabindex, so the nav
could not be focused at all (audit 2026-12-29, L4). Live/assets/tab_a11y.js
adds the tab pattern; this drives it the way a keyboard user would.
"""

from __future__ import annotations

import pytest

pytestmark = [pytest.mark.browser, pytest.mark.slow]


def test_group_tabs_are_tabs_and_switch_from_the_keyboard(app_page):
    page = app_page.page
    assert page.evaluate("document.documentElement.lang") == "en"
    page.wait_for_selector('#nav-groups[role="tablist"]')

    roles = page.eval_on_selector_all(
        "#nav-groups .tab",
        "tabs => tabs.map(t => [t.getAttribute('role'), t.getAttribute('tabindex'), t.getAttribute('aria-selected')])",
    )
    assert [r[0] for r in roles] == ["tab"] * len(roles)
    assert roles[0][1:] == ["0", "true"], roles
    assert all(r[1:] == ["-1", "false"] for r in roles[1:]), roles

    page.focus("#nav-groups .tab--selected")
    page.keyboard.press("ArrowRight")
    focused = page.evaluate("document.activeElement.textContent.trim()")
    assert focused == "Markets"
    page.keyboard.press("Enter")
    page.wait_for_function(
        "() => document.querySelector('#nav-groups .tab--selected').textContent.trim() === 'Markets'"
    )
    page.wait_for_function(
        "() => document.querySelector('#nav-groups .tab--selected').getAttribute('aria-selected') === 'true'"
    )
    assert not app_page.errors, app_page.errors


def test_nav_labels_are_vertically_centred(app_page):
    gaps = app_page.page.eval_on_selector_all(
        "#nav-groups .tab",
        """tabs => tabs.map(t => {
            const b = t.getBoundingClientRect();
            const s = t.querySelector('span').getBoundingClientRect();
            return Math.abs((s.top - b.top) - (b.bottom - s.bottom));
        })""",
    )
    assert max(gaps) <= 2, f"label off-centre by {gaps}px (was 2px from the top of a 44px tab)"
