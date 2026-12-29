"""The Subsystem Health panel reports the live collector, not an import-time snapshot.

bd ReEquity-ffe: the panel used to be rendered into ``app.layout``, which is
built before any subsystem registers, so it always said "1 of 1". The browser
test in tests/browser/ checks the end-to-end count; these check the mechanism
without a browser.
"""

from __future__ import annotations

import re

import pytest
from dash.exceptions import PreventUpdate

from services.platform_health import STATUS_FAILED, STATUS_REGISTERED, StartupHealth
from services.platform_health.health_callbacks import render_subsystem_health
from ui.settings_ui import build_settings_tab


def _text(component) -> str:
    if component is None or isinstance(component, (int, float)):
        return "" if component is None else str(component)
    if isinstance(component, str):
        return component
    if isinstance(component, (list, tuple)):
        return " ".join(_text(c) for c in component)
    return _text(getattr(component, "children", None))


def test_panel_counts_what_was_recorded_by_the_time_settings_opens():
    health = StartupHealth()
    health.record("ENV (.env load)", STATUS_REGISTERED)
    early = _text(render_subsystem_health("settings", health))
    assert "1 of 1 subsystems registered" in early

    # Registrations that happen after the layout was built must be shown.
    health.record("NEWSROOM", STATUS_REGISTERED)
    health.record("EXPERIMENTS", STATUS_FAILED, "ImportError: boom")
    later = _text(render_subsystem_health("settings", health))
    assert "2 of 3 subsystems registered" in later
    assert "EXPERIMENTS" in later and "boom" in later


@pytest.mark.parametrize("screen", ["newsroom", "watch", None])
def test_panel_does_not_rerender_for_other_screens(screen):
    with pytest.raises(PreventUpdate):
        render_subsystem_health(screen, StartupHealth())


def test_settings_layout_carries_no_frozen_count():
    text = _text(build_settings_tab())
    stale = re.search(r"\d+ of \d+ subsystems registered", text)
    assert not stale, (
        f"the Settings layout is built before registration; {stale.group(0)!r} is stale"
    )
