"""The Settings > Subsystem Health panel reports what the boot actually did.

bd ReEquity-rf5. The panel exists so that a subsystem whose registration
failed (silently, inside its guard) becomes visible. It is only useful if its
count matches the "[HEALTH] N of M subsystems registered" line the same boot
printed.
"""

from __future__ import annotations

import re

import pytest

pytestmark = [pytest.mark.browser, pytest.mark.slow]

_HEADLINE = re.compile(r"(\d+) of (\d+) subsystems registered")


@pytest.mark.xfail(
    strict=True,
    reason="bd ReEquity-ffe: health panel built before subsystems register",
)
def test_settings_health_panel_matches_startup_log(app_page, live_app):
    assert live_app.health is not None, (
        f"no '[HEALTH] N of M subsystems registered' line in {live_app.log_path}"
    )
    page = app_page.page
    page.locator("#nav-groups .tab", has_text=re.compile("^settings$", re.I)).click()
    app_page.settle()

    headline = page.locator(".settings-health-headline").first.text_content() or ""
    match = _HEADLINE.search(headline)
    assert match, f"Subsystem Health panel shows no count: {headline!r}"
    shown = (int(match.group(1)), int(match.group(2)))
    assert shown == live_app.health, (
        f"panel says {shown[0]} of {shown[1]}, boot log says "
        f"{live_app.health[0]} of {live_app.health[1]}"
    )
