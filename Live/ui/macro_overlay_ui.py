from __future__ import annotations

from dash import dcc, html


DEFAULT_SERIES_IDS = (
    "CPIAUCSL,CPILFESL,PCEPI,PCEPILFE,DGS2,DGS10,FEDFUNDS,T10Y2Y,"
    "VIXCLS,SP500,NASDAQCOM,PAYEMS,UNRATE,UMCSENT,IPMAN,INDPRO,"
    "DGORDER,AMTMNO,DCOILWTICO"
)


# The bars/macro directory defaults below keep their historical "autolab_"
# names on purpose: the owner has data there, and renaming the on-disk
# directories would orphan it (bd ReEquity-1lg).
def build_macro_overlay_panel(*args, **kwargs):
    return html.Div(
        className="macro-overlay-page",
        children=[
            html.Div(
                className="macro-overlay-hero",
                children=[
                    html.Div("Macro Overlay", className="surfaceTextWhite"),
                    html.Div(
                        "Simulation-only macro hypothesis testing from approved research evidence. "
                        "No broker access. No order placement.",
                        className="macro-overlay-subtitle",
                    ),
                ],
            ),
            html.Div(
                className="macro-overlay-controls",
                children=[
                    html.Div(
                        className="control-box",
                        children=[
                            html.Label("Bars directory"),
                            dcc.Input(
                                id="macro-overlay-bars-dir",
                                value="data/autolab_bars",
                                type="text",
                                debounce=True,
                                className="macro-overlay-input",
                            ),
                        ],
                    ),
                    html.Div(
                        className="control-box",
                        children=[
                            html.Label("Macro directory"),
                            dcc.Input(
                                id="macro-overlay-macro-dir",
                                value="data/autolab_macro",
                                type="text",
                                debounce=True,
                                className="macro-overlay-input",
                            ),
                        ],
                    ),
                    html.Div(
                        className="control-box",
                        children=[
                            html.Label("Symbols"),
                            dcc.Input(
                                id="macro-overlay-symbols",
                                value="SPY,QQQ,XLK,SMH,XLI,IWM",
                                type="text",
                                debounce=True,
                                className="macro-overlay-input",
                            ),
                        ],
                    ),
                    html.Div(
                        className="control-box macro-overlay-series-box",
                        children=[
                            html.Label("FRED series IDs"),
                            dcc.Textarea(
                                id="macro-overlay-series-ids",
                                value=DEFAULT_SERIES_IDS,
                                className="macro-overlay-textarea",
                            ),
                        ],
                    ),
                    html.Div(
                        className="macro-overlay-button-row",
                        children=[
                            html.Button(
                                "Refresh FRED macro CSVs",
                                id="macro-overlay-refresh-macro",
                                n_clicks=0,
                                className="newsroom-btn",
                                title="Download/update local FRED CSVs into the macro directory.",
                            ),
                            html.Button(
                                "Run baseline vs macro overlay",
                                id="macro-overlay-run-comparison",
                                n_clicks=0,
                                className="newsroom-btn",
                            ),
                            html.Button(
                                "Clear",
                                id="macro-overlay-clear",
                                n_clicks=0,
                                className="newsroom-btn danger",
                            ),
                        ],
                    ),
                ],
            ),
            html.Div(
                className="macro-overlay-safety",
                children="Simulation-only. Results are research artifacts, not trade instructions.",
            ),
            dcc.Loading(
                type="default",
                children=[
                    html.Div(id="macro-overlay-status", className="macro-overlay-status"),
                    html.Div(id="macro-overlay-artifacts", className="macro-overlay-artifacts"),
                    html.Div(id="macro-overlay-top-table", className="macro-overlay-table-wrap"),
                    dcc.Markdown(id="macro-overlay-summary", className="macro-overlay-summary"),
                ],
            ),
            dcc.Store(id="macro-overlay-last-results", storage_type="session"),
        ],
    )
