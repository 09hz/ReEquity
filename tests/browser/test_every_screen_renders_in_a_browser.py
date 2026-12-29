"""Every navigation group and every screen renders in a real browser.

bd ReEquity-rf5. The app registers each subsystem inside a guard and sets
``suppress_callback_exceptions=True``, so a broken screen does not stop the
boot — it only shows up in the browser. This walks the whole navigation the
way a user would and fails on any console error, page error, or traceback text.

The screens are discovered from the DOM. Only the groups are pinned, so a new
screen is covered automatically and a missing group is reported.
"""

from __future__ import annotations

import pytest

pytestmark = [pytest.mark.browser, pytest.mark.slow]

EXPECTED_GROUPS = {"Research", "Markets", "Backtest", "Data", "Settings"}
FORBIDDEN_TEXT = ("Traceback", "Error loading layout")


def _label(locator) -> str:
    # The tabs are upper-cased by CSS; textContent keeps the authored label.
    return " ".join(locator.text_content().split())


def _problems(app_page, screen: str) -> list[str]:
    found = [f"{screen}: {err}" for err in app_page.errors]
    app_page.errors.clear()
    body = app_page.page.locator("body").inner_text()
    found += [
        f"{screen}: visible text contains {text!r}" for text in FORBIDDEN_TEXT if text in body
    ]
    return found


def test_every_screen_renders_without_errors(app_page):
    page = app_page.page
    failures = _problems(app_page, "initial load")

    groups = page.locator("#nav-groups .tab")
    group_labels = [_label(groups.nth(i)) for i in range(groups.count())]
    assert group_labels, "no navigation groups found under #nav-groups"
    missing = EXPECTED_GROUPS - set(group_labels)
    assert not missing, f"navigation groups missing: {sorted(missing)} (found {group_labels})"

    screens_seen: list[str] = []
    for gi, group in enumerate(group_labels):
        groups.nth(gi).click()
        app_page.settle()
        failures += _problems(app_page, f"group {group}")

        tabs = page.locator("#main-tabs .tab")
        visible = [ti for ti in range(tabs.count()) if tabs.nth(ti).is_visible()]
        for ti in visible:
            screen = f"{group} / {_label(tabs.nth(ti))}"
            tabs.nth(ti).click()
            app_page.settle()
            failures += _problems(app_page, screen)
            screens_seen.append(screen)

    assert screens_seen, "no screen tab was visible in any group"
    assert not failures, "screens rendered with errors:\n" + "\n".join(failures)
