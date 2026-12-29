"""Render the Subsystem Health panel when Settings is opened (bd ReEquity-ffe).

``app.layout`` is built near the top of ``Live/app.py``, before any subsystem
registers, so a panel rendered into the layout froze at whatever had been
recorded by then: "1 of 1" (only the .env load) while the boot printed
"13 of 13". The panel is now filled at request time from the live collector,
by which point every registration guard has recorded its outcome.

Per AGENTS.md rule 1 this package owns its callback; ``app.py`` only calls
``register_platform_health_callbacks(app)``.
"""

from __future__ import annotations

from dash import Input, Output
from dash.exceptions import PreventUpdate

from .health_ui import build_subsystem_health_layout
from .startup_health import STARTUP_HEALTH, StartupHealth

PANEL_ID = "settings-subsystem-health"
SETTINGS_SCREEN = "settings"


def render_subsystem_health(screen: str | None, health: StartupHealth | None = None):
    """The panel for the Settings screen; no update for any other screen."""
    if screen != SETTINGS_SCREEN:
        raise PreventUpdate
    return build_subsystem_health_layout(health or STARTUP_HEALTH)


def register_platform_health_callbacks(app) -> None:
    app.callback(
        Output(PANEL_ID, "children"),
        Input("main-tabs", "value"),
    )(render_subsystem_health)
