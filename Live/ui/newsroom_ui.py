from __future__ import annotations

from typing import Any
from dash import dcc, html
from services.research.newsroom_callbacks import NO_RECOMMENDATIONS_MESSAGE, NO_RESULTS_MESSAGE
from services.research.sources import all_sources, default_selected_sources, selector_options
from ui.chart_theme import empty_panel_message
from ui.macro_overlay_ui import build_macro_overlay_panel


def _load_source_cards() -> list[Any]:
    sources = sorted(all_sources(), key=lambda s: (s.priority, s.category, s.display_name))

    cards = []
    for source in sources:
        authority = source.authority.value
        cards.append(
            html.Div(
                className="newsroom-source-card",
                children=[
                    html.Div([html.Div(source.display_name, className="newsroom-source-name"), html.Div([html.Span(source.category, className="newsroom-badge"), html.Span(authority, className=f"newsroom-badge newsroom-authority-{authority}")], className="newsroom-source-badges")], className="newsroom-source-card-top"),
                    html.Div(source.description, className="newsroom-source-desc"),
                    # A source may have no page of its own -- the generic news
                    # bucket is a category, not a publisher (bd ReEquity-liz.4).
                    # An <a href=""> would reload the app, so offer no link at
                    # all rather than a dead one.
                    *([html.A("Open source", href=source.homepage_url, target="_blank", className="newsroom-source-link")] if source.homepage_url else []),
                ],
            )
        )
    return cards


def build_research_brief_store() -> Any:
    """The research brief, mounted at the app root rather than inside the tab.

    dcc.Tabs unmounts the screens that are not showing, and a session Store
    that remounts restores its sessionStorage copy over whatever its data
    became meanwhile. Inside the Newsroom tab, an item another screen added
    (Economic Trends, bd ReEquity-liz.12.4) was therefore wiped the moment
    the user opened the Newsroom to look at it. Measured in a browser.
    """
    return dcc.Store(id="newsroom-brief-store", data=[], storage_type="session")


def build_newsroom_tab(*args: Any, **kwargs: Any) -> Any:
    source_options = selector_options()

    return html.Div(
        className="newsroom-page",
        children=[
            dcc.Store(id="newsroom-results-store", data=[], storage_type="session"),
            dcc.Store(id="newsroom-recommendations-store", data=[], storage_type="session"),
            dcc.Download(id="newsroom-download-json"),
            dcc.Download(id="newsroom-download-markdown"),
            html.Div(
                className="newsroom-hero",
                children=[
                    html.Div([html.Div("Newsroom", className="newsroom-title"), html.Div("Interactive research workspace for trusted sources, clickable links, research briefs, and future AI research context.", className="newsroom-subtitle")]),
                    html.Div([html.Span("Read-only research", className="newsroom-pill"), html.Span("No broker access", className="newsroom-pill newsroom-pill-safe"), html.Span("User-selected AI context", className="newsroom-pill newsroom-pill-safe")], className="newsroom-pill-row"),
                ],
            ),
            html.Div(
                className="newsroom-grid",
                children=[
                    html.Div(
                        className="newsroom-panel",
                        children=[
                            html.Div("Research Search", className="newsroom-panel-title"),
                            html.Label("Topic, ticker, or question", className="newsroom-label"),
                            dcc.Input(id="newsroom-topic-input", type="text", value="inflation rates Fed market conditions", debounce=True, className="newsroom-input field-lg", placeholder="Example: MSFT inflation rates Fed semiconductors"),
                            html.Label("Sources", className="newsroom-label"),
                            dcc.Checklist(id="newsroom-source-filter", options=source_options, value=default_selected_sources(), className="newsroom-checklist", inputClassName="newsroom-check-input", labelClassName="newsroom-check-label"),
                            html.Div([html.Button("Fetch Research", id="newsroom-fetch", n_clicks=0, className="newsroom-btn primary"), html.Button("Add Selected to Brief", id="newsroom-add-selected", n_clicks=0, className="newsroom-btn"), html.Button("Clear Brief", id="newsroom-clear-brief", n_clicks=0, className="newsroom-btn danger")], className="newsroom-button-row"),
                            html.Div(id="newsroom-status", className="newsroom-status"),
                            html.Div(
                                className="newsroom-recommendation-panel",
                                children=[
                                    html.Div("Evidence Recommendation Queue", className="newsroom-panel-subtitle"),
                                    html.Div(
                                        "Generate missing-source candidates from the current brief. Review them, then approve only what you want added.",
                                        className="newsroom-help-text",
                                    ),
                                    html.Div(
                                        [
                                            html.Button("Generate Missing Evidence Recommendations", id="newsroom-generate-recommendations", n_clicks=0, className="newsroom-btn"),
                                            html.Button("Approve Selected Recommendations", id="newsroom-approve-recommendations", n_clicks=0, className="newsroom-btn"),
                                            html.Button("Reject Selected", id="newsroom-reject-recommendations", n_clicks=0, className="newsroom-btn danger"),
                                        ],
                                        className="newsroom-button-row",
                                    ),
                                    dcc.Checklist(
                                        id="newsroom-recommendation-selection",
                                        options=[],
                                        value=[],
                                        className="newsroom-result-checklist",
                                        inputClassName="newsroom-check-input",
                                        labelClassName="newsroom-result-label",
                                    ),
                                    html.Div(id="newsroom-recommendation-status", className="newsroom-status", children=empty_panel_message(NO_RECOMMENDATIONS_MESSAGE)),
                                    html.Pre(id="newsroom-recommendation-preview", className="newsroom-brief-preview"),
                                ],
                            ),
                        ],
                    ),
                    html.Div(
                        className="newsroom-panel",
                        children=[
                            html.Div("Results", className="newsroom-panel-title"),
                            html.Div("Select results, open links, then add selected items to the research brief.", className="newsroom-help-text"),
                            dcc.Checklist(id="newsroom-result-selection", options=[], value=[], className="newsroom-result-checklist", inputClassName="newsroom-check-input", labelClassName="newsroom-result-label"),
                            html.Div(id="newsroom-results-list", className="newsroom-results-list", children=empty_panel_message(NO_RESULTS_MESSAGE)),
                        ],
                    ),
                ],
            ),
            html.Div(
                className="newsroom-panel newsroom-brief-panel",
                children=[
                    html.Div([html.Div("Research Brief", className="newsroom-panel-title"), html.Div([html.Button("Export JSON", id="newsroom-export-json", n_clicks=0, className="newsroom-btn"), html.Button("Export Markdown", id="newsroom-export-markdown", n_clicks=0, className="newsroom-btn"), html.Button("Send Brief to Strategy AI", id="newsroom-send-to-ai", n_clicks=0, className="newsroom-btn disabled", disabled=True)], className="newsroom-button-row")], className="newsroom-brief-header"),
                    html.Div("Add selected results to the brief, then send the selected brief to Strategy AI as read-only advisory context.", className="newsroom-help-text"),
                    html.Div(
                        id="research-analyst-panel",
                        className="research-analyst-panel",
                        children=[
                            html.Div("AI Research Analyst", className="research-analyst-title"),
                            html.Div(
                                "Ask questions about the current Newsroom brief. Answers are grounded in the evidence packet and source links.",
                                className="research-analyst-subtitle",
                            ),
                            dcc.Textarea(
                                id="research-analyst-question",
                                value="",
                                placeholder="Example: What are the most important highlights, how valid is the evidence, and what is the likely market/stock impact?",
                                className="research-analyst-question field-text",
                            ),
                            html.Div(
                                className="research-analyst-controls",
                                children=[
                                    html.Div(
                                        className="research-analyst-control research-analyst-control-max-output",
                                        children=[
                                            html.Label("Max output tokens", className="research-analyst-label"),
                                            dcc.Input(
                                                id="research-analyst-max-output",
                                                type="number",
                                                min=800,
                                                max=8000,
                                                step=100,
                                                value=3000,
                                                className="research-analyst-number field-num",
                                            ),
                                            html.Div(
                                                "Recommended: 3,000-5,000 for market impact, sector, and correlation questions. This is an output-token cap, not a credit estimate.",
                                                className="research-analyst-help",
                                            ),
                                        ],
                                    ),
                                    html.Div(
                                        className="research-analyst-control",
                                        children=[
                                            html.Label("Output style", className="research-analyst-label"),
                                            dcc.Dropdown(
                                                id="research-analyst-style",
                                                options=[
                                                    {"label": "Concise", "value": "concise"},
                                                    {"label": "Detailed", "value": "detailed"},
                                                    {"label": "Bullet brief", "value": "bullet_brief"},
                                                    {"label": "Validity check", "value": "validity_check"},
                                                ],
                                                value="concise",
                                                clearable=False,
                                                searchable= False,
                                                className = "textColor field-sm"
                                            ),
                                        ],
                                    ),
                                ],
                            ),
                            # Own row, not a cell of .research-analyst-controls
                            # (bd ReEquity-3d0.9): that grid is auto-fit over
                            # FIELDS, so the button took a whole 1fr column --
                            # 441px for a 160px label -- and would stretch to
                            # the field height the day align-items changes.
                            html.Div(
                                className="research-analyst-actions",
                                children=[
                                    html.Button(
                                        "Ask Research Analyst",
                                        id="research-analyst-ask",
                                        n_clicks=0,
                                        className="newsroom-btn",
                                    ),
                                ],
                            ),
                            html.Div(id="research-analyst-status", className="research-analyst-status"),
                            html.Div(id="research-analyst-response", className="research-analyst-response"),
                            html.Div(id="research-analyst-sources", className="research-analyst-sources"),
                        ],
                    ),

                    html.Pre(id="newsroom-brief-preview", className="newsroom-brief-preview"),
                ],
            ),
            html.Div(
                className="newsroom-panel newsroom-macro-overlay-panel",
                children=[build_macro_overlay_panel()],
            ),
            html.Div(className="newsroom-panel", children=[html.Div("Trusted Source Registry", className="newsroom-panel-title"), html.Div(_load_source_cards(), className="newsroom-source-grid")]),
        ],
    )

# The v23.3 "Newsroom Auto Lab Render Removal" block was DELETED on 2026-11-27.
#
# It monkey-patched every build/layout/tab/page/render/newsroom callable in this
# module's globals() at import time, passing each return value through a cleaner
# that deleted any component whose id or className contained "autolab" - and any
# short text node mentioning "auto lab". That stripped the Macro Overlay panel
# from the rendered tree while its 12 callbacks stayed registered, producing a
# fully-wired dead feature, and it was a landmine for any future component or
# help string using those words.
#
# The owner's decision was to RESTORE the panel, so the block is gone and
# build_macro_overlay_panel() renders normally from its declaration above.
# See bd ReEquity-0ih.8. Do not reintroduce import-time layout rewriting:
# AGENTS.md rule 1 (no appended wiring blocks) and rule 6 (two mechanisms is a
# bug) both forbid it. To hide a panel, delete the lines that add it.
