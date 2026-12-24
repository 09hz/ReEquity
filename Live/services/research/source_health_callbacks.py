"""Run the research source check when asked (bd ReEquity-liz.6)."""
from __future__ import annotations

from datetime import datetime

from dash import Input, Output
from dash.exceptions import PreventUpdate

from services.research.source_health import check_all_sources
from ui.source_health_ui import RESULTS_ID, RUN_BUTTON_ID, render_source_health


def run_source_health(n_clicks: int | None) -> list:
    if not n_clicks:
        raise PreventUpdate
    started = datetime.now()
    return render_source_health(check_all_sources(), started)


def register_source_health_callbacks(app) -> None:
    app.callback(
        Output(RESULTS_ID, "children"),
        Input(RUN_BUTTON_ID, "n_clicks"),
        running=[(Output(RUN_BUTTON_ID, "disabled"), True, False)],
        prevent_initial_call=True,
    )(run_source_health)
