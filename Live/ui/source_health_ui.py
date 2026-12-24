"""Settings panel for the on-demand research source check (bd ReEquity-liz.6).

Uses the row and badge classes of the Subsystem Health panel. Nothing is checked
while building the layout; ``services.research.source_health_callbacks`` runs
the check when the button is pressed.
"""
from __future__ import annotations

from datetime import datetime

from dash import html

from services.research.source_health import (
    HEALTHY,
    KEY_REJECTED,
    UNREACHABLE,
    SourceHealthResult,
)

RUN_BUTTON_ID = "source-health-run"
RESULTS_ID = "source-health-results"

_BADGE_CLASS = {
    HEALTHY: "settings-badge-ok",
    KEY_REJECTED: "settings-badge-bad",
    UNREACHABLE: "settings-badge-bad",
}
_ROW_STATUS = {HEALTHY: "registered", KEY_REJECTED: "failed", UNREACHABLE: "failed"}


def build_source_health_layout() -> html.Div:
    return html.Div(
        [
            html.Button(
                "Check sources now", id=RUN_BUTTON_ID, n_clicks=0, className="secondary-button"
            ),
            html.Div(
                "Not checked yet. No source status is known.",
                id=RESULTS_ID,
                className="settings-muted",
            ),
        ],
        className="settings-health",
    )


def _row(result: SourceHealthResult) -> html.Div:
    facts = " | ".join(f"{key}: {value}" for key, value in result.details.items())
    others = [text for text in [*result.errors, *result.warnings] if text != result.status]
    children = [
        html.Span(
            result.verdict,
            className=f"settings-badge {_BADGE_CLASS.get(result.verdict, 'settings-badge-warn')}",
        ),
        html.Span(result.source_name, className="settings-health-name"),
        html.Span(result.status, className="settings-health-detail"),
        *(html.Div(text, className="settings-health-detail") for text in others),
        html.Div(facts, className="settings-row-note"),
    ]
    status = _ROW_STATUS.get(result.verdict, "degraded")
    return html.Div(children, className=f"settings-health-row settings-health-{status}")


def render_source_health(results: list[SourceHealthResult], run_at: datetime) -> list:
    stamp = run_at.astimezone().strftime("%Y-%m-%d %H:%M:%S %Z")
    header = html.Div(
        f"Last run: {stamp}. These results describe that moment only.",
        className="settings-muted",
    )
    if not results:
        return [header, html.Div("UNKNOWN: no source declares a check.")]
    return [header, *(_row(result) for result in results)]
