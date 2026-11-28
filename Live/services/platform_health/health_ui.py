"""Dash rendering for the startup health report.

bd ReEquity-37j.3. Separated from ``startup_health.py`` so that module stays
dash-free and can be imported as ``app.py``'s first act.

Per AGENTS.md rule 1 this package exposes its own ``build_*_layout()``, which
``ui/settings_ui.py`` imports declaratively — rather than another block being
appended to ``app.py``.

Why the panel matters as much as the console banner: the terminal that printed
the startup report is routinely closed, scrolled past, or never seen at all
when the app is started from a shortcut. A failure a user cannot see is a
failure they will report as "the tab is empty".
"""
from __future__ import annotations

from typing import Any

from dash import html

from .startup_health import (
    STARTUP_HEALTH,
    STATUS_DEGRADED,
    STATUS_FAILED,
    STATUS_REGISTERED,
    StartupHealth,
)

_BADGE_CLASS = {
    STATUS_REGISTERED: "settings-badge-ok",
    STATUS_FAILED: "settings-badge-bad",
    STATUS_DEGRADED: "settings-badge-warn",
}

_BADGE_TEXT = {
    STATUS_REGISTERED: "OK",
    STATUS_FAILED: "FAILED",
    STATUS_DEGRADED: "DEGRADED",
}


def _row(name: str, status: str, detail: str, error_type: str) -> html.Div:
    message = detail
    if error_type:
        message = f"{error_type}: {detail}" if detail else error_type

    children: list[Any] = [
        html.Span(
            _BADGE_TEXT.get(status, status.upper()),
            className=f"settings-badge {_BADGE_CLASS.get(status, '')}",
        ),
        html.Span(name, className="settings-health-name"),
    ]
    if message:
        children.append(html.Span(message, className="settings-health-detail"))

    return html.Div(children, className=f"settings-health-row settings-health-{status}")


def build_subsystem_health_layout(health: StartupHealth | None = None) -> html.Div:
    """Render the registration outcomes collected at startup.

    ``health`` defaults to the live module-level collector, so the panel always
    reflects the running process rather than a snapshot taken at import time.
    """
    report = health or STARTUP_HEALTH
    payload = report.to_dict()
    counts = payload["counts"]
    total = len(payload["subsystems"])

    if total == 0:
        return html.Div(
            [
                html.Div("UNKNOWN", className="settings-badge settings-badge-warn"),
                html.Span(
                    "No subsystem outcomes were recorded. The health collector was "
                    "not wired into startup, so this panel cannot confirm anything.",
                    className="settings-health-detail",
                ),
            ],
            className="settings-health-row settings-health-failed",
        )

    headline = f"{counts[STATUS_REGISTERED]} of {total} subsystems registered"
    status_class = "settings-badge-ok" if payload["ok"] else "settings-badge-bad"

    children: list[Any] = [
        html.Div(
            [
                html.Span(
                    "HEALTHY" if payload["ok"] else "ATTENTION",
                    className=f"settings-badge {status_class}",
                ),
                html.Span(headline, className="settings-health-headline"),
            ],
            className="settings-health-summary",
        )
    ]

    if payload["duplicates"]:
        children.append(
            html.Div(
                [
                    html.Span("DUPLICATE", className="settings-badge settings-badge-warn"),
                    html.Span(
                        "Registered more than once: "
                        + ", ".join(payload["duplicates"])
                        + ". Duplicate wiring is idempotent here, so it does not error — "
                        "it just means one panel is built by two code paths.",
                        className="settings-health-detail",
                    ),
                ],
                className="settings-health-row settings-health-degraded",
            )
        )

    # Failures first: the reason to open this panel is to find them.
    ordering = {STATUS_FAILED: 0, STATUS_DEGRADED: 1, STATUS_REGISTERED: 2}
    for entry in sorted(
        payload["subsystems"], key=lambda e: (ordering.get(e["status"], 9), e["name"])
    ):
        children.append(
            _row(entry["name"], entry["status"], entry["detail"], entry["error_type"])
        )

    return html.Div(children, className="settings-health")
