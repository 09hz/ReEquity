"""Research Loop controls panel: layout.

Moved out of the ``_v24_9_1_*`` block in ``Live/app.py`` with its behaviour
unchanged (bd ReEquity-0e6).

The panel renders inside the Quant Dashboard page. It used to get there by
searching the entire layout for a component whose ``className`` contained
``quant-native-page`` and splicing itself into that component's ``children``
at hardcoded index 2. When the search missed, it printed one line and
returned - while the subsystem still recorded ``registered``, so the startup
health report stayed green with the panel absent. ``app.py`` now passes this
panel to ``build_quant_dashboard_layout(extra_panels=...)``, so a wiring
mistake is an ImportError or a TypeError instead of a silent omission.

Simulation only: the run button drives ``services.research_loop.orchestrator``
with ``mode="simulation_only"``. No broker calls, no order placement
(bd ReEquity-8ez).
"""

from __future__ import annotations

from typing import Any

from dash import dcc, html

__all__ = [
    "DEFAULT_SYMBOLS",
    "DEFAULT_THEME",
    "EVALUATION_MODES",
    "build_research_loop_panel",
    "parse_symbols",
]

DEFAULT_THEME = "AI infrastructure semiconductors"
DEFAULT_SYMBOLS = ["AMD", "NVDA", "SMH"]

# These must match orchestrator.py's --evaluation-mode choices and the modes
# evaluation_pipeline.py accepts; an unrecognised mode there silently degrades
# to proxy scoring with only an "unknown_evaluation_mode" warning.
EVALUATION_MODES = ("proxy", "hybrid_safe", "real_required")

BACKENDS = ("sqlite", "postgres")


def parse_symbols(value: Any) -> list[str]:
    """Split a user-typed symbol string, de-duplicated and upper-cased."""
    symbols: list[str] = []
    for part in str(value or "").replace(";", ",").split(","):
        cleaned = part.strip().upper()
        if cleaned and cleaned not in symbols:
            symbols.append(cleaned)
    return symbols or list(DEFAULT_SYMBOLS)


def build_research_loop_panel() -> Any:
    """Build the Research Loop controls card."""
    return html.Div(
        id="research-loop-controls-panel",
        className="quant-native-card research-loop-controls-panel",
        children=[
            html.Div(
                className="research-loop-controls-header",
                children=[
                    html.Div(
                        children=[
                            html.H3("Research Loop"),
                            html.Div(
                                "Generate strategy candidates, proxy-test them, store results in Quant Schema, then auto-refresh this dashboard.",
                                className="quant-native-muted",
                            ),
                        ]
                    ),
                    html.Div("Simulation only", className="research-loop-safety-pill"),
                ],
            ),
            html.Div(
                className="research-loop-controls-grid",
                children=[
                    html.Label("Theme"),
                    dcc.Input(
                        id="research-loop-theme",
                        type="text",
                        value=DEFAULT_THEME,
                        debounce=True,
                        className="inputInteriorValueBlack",
                    ),
                    html.Label("Symbols"),
                    dcc.Input(
                        id="research-loop-symbols",
                        type="text",
                        value=",".join(DEFAULT_SYMBOLS),
                        debounce=True,
                        className="inputInteriorValueBlack",
                    ),
                    html.Label("Candidates"),
                    dcc.Input(
                        id="research-loop-max-candidates",
                        type="number",
                        min=1,
                        max=25,
                        step=1,
                        value=5,
                        debounce=True,
                        className="inputInteriorValueBlack",
                    ),
                    html.Label("Backend"),
                    dcc.Dropdown(
                        id="research-loop-backend",
                        value="sqlite",
                        clearable=False,
                        searchable=False,
                        options=[
                            {"label": "SQLite fallback", "value": "sqlite"},
                            {"label": "PostgreSQL", "value": "postgres"},
                        ],
                        className="dropdownInteriorValueBlack",
                    ),
                    html.Label("Evaluation"),
                    dcc.Dropdown(
                        id="research-loop-evaluation-mode",
                        value="hybrid_safe",
                        clearable=False,
                        searchable=False,
                        options=[
                            {"label": "Hybrid (real, proxy fallback)", "value": "hybrid_safe"},
                            {"label": "Real engine required", "value": "real_required"},
                            {"label": "Proxy only", "value": "proxy"},
                        ],
                        className="dropdownInteriorValueBlack",
                    ),
                    html.Div(),
                    html.Button(
                        "Run Research Loop",
                        id="research-loop-run-button",
                        n_clicks=0,
                        className="research-loop-run-button",
                    ),
                ],
            ),
            html.Div(
                id="research-loop-run-status",
                className="research-loop-run-status quant-native-muted",
                children="Ready. This runs a simulation-only research loop and writes results to Quant Schema.",
            ),
            html.Div(
                id="research-loop-last-report",
                className="research-loop-last-report",
            ),
        ],
    )
