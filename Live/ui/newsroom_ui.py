from __future__ import annotations

from typing import Any
from dash import dcc, html
from ui.structured_evidence_preview_ui import build_structured_evidence_preview_panel
from ui.research_autolab_ui import build_research_autolab_panel


def _safe_get(obj: Any, *names: str, default: str = "") -> str:
    for name in names:
        value = obj.get(name) if isinstance(obj, dict) else getattr(obj, name, None)
        if value is not None and str(value).strip():
            return str(value)
    return default


def _load_source_cards() -> list[Any]:
    try:
        from services.research.source_registry import build_default_source_registry
        registry = build_default_source_registry()
        sources = registry.all() if hasattr(registry, "all") else list(registry)
    except Exception:
        sources = [
            {"name": "FRED", "category": "macro", "description": "Federal Reserve economic time-series research.", "url": "https://fred.stlouisfed.org/", "authority": "official"},
            {"name": "SEC EDGAR", "category": "filings", "description": "Company filings and disclosure research.", "url": "https://www.sec.gov/edgar", "authority": "official"},
            {"name": "BLS", "category": "labor/inflation", "description": "Labor, CPI, PPI, and employment statistics.", "url": "https://www.bls.gov/data/", "authority": "official"},
            {"name": "BEA", "category": "macro", "description": "GDP, income, spending, and national accounts.", "url": "https://www.bea.gov/data", "authority": "official"},
        ]

    cards = []
    for source in sources:
        name = _safe_get(source, "name", "title", "id", default="Research Source")
        category = _safe_get(source, "category", "source_type", "kind", default="research")
        authority = _safe_get(source, "authority", "trust_level", "quality", "reliability", default="trusted")
        description = _safe_get(source, "description", "summary", "notes", default="")
        url = _safe_get(source, "url", "base_url", "home_url", "docs_url", default="#")
        cards.append(
            html.Div(
                className="newsroom-source-card",
                children=[
                    html.Div([html.Div(name, className="newsroom-source-name"), html.Div([html.Span(category, className="newsroom-badge"), html.Span(authority, className="newsroom-badge newsroom-badge-muted")], className="newsroom-source-badges")], className="newsroom-source-card-top"),
                    html.Div(description, className="newsroom-source-desc"),
                    html.A("Open source", href=url, target="_blank", className="newsroom-source-link"),
                ],
            )
        )
    return cards


def build_newsroom_tab(*args: Any, **kwargs: Any) -> Any:
    source_options = [
        {"label": "FRED", "value": "fred"},
        {"label": "SEC EDGAR", "value": "sec"},
        {"label": "BLS", "value": "bls"},
        {"label": "BEA", "value": "bea"},
        {"label": "Federal Reserve", "value": "fed"},
        {"label": "Treasury", "value": "treasury"},
        {"label": "IMF", "value": "imf"},
        {"label": "World Bank", "value": "worldbank"},
        {"label": "WEF", "value": "wef"},
        {"label": "General Economic News", "value": "news"},
    ]

    return html.Div(
        className="newsroom-page",
        children=[
            dcc.Store(id="newsroom-results-store", data=[], storage_type="session"),
            dcc.Store(id="newsroom-brief-store", data=[], storage_type="session"),
            dcc.Store(id="newsroom-recommendations-store", data=[], storage_type="session"),
            dcc.Store(id="newsroom-rejected-recommendations-store", data=[], storage_type="session"),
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
                            dcc.Input(id="newsroom-topic-input", type="text", value="inflation rates Fed market conditions", debounce=True, className="newsroom-input", placeholder="Example: MSFT inflation rates Fed semiconductors"),
                            html.Label("Sources", className="newsroom-label"),
                            dcc.Checklist(id="newsroom-source-filter", options=source_options, value=["fred", "sec", "bls", "bea", "fed", "news"], className="newsroom-checklist", inputClassName="newsroom-check-input", labelClassName="newsroom-check-label"),
                            html.Div([html.Button("Fetch Research", id="newsroom-fetch", n_clicks=0, className="newsroom-btn"), html.Button("Add Selected to Brief", id="newsroom-add-selected", n_clicks=0, className="newsroom-btn"), html.Button("Clear Brief", id="newsroom-clear-brief", n_clicks=0, className="newsroom-btn danger")], className="newsroom-button-row"),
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
                                            html.Button("Approve Selected Recommendations", id="newsroom-approve-recommendations", n_clicks=0, className="newsroom-btn "),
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
                                    html.Div(id="newsroom-recommendation-status", className="newsroom-status"),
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
                            html.Div(id="newsroom-results-list", className="newsroom-results-list"),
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
                                className="research-analyst-question",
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
                                                className="research-analyst-number",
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
                                                className = "textColor"
                                            ),
                                        ],
                                    ),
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
                className="newsroom-section newsroom-structured-evidence-section",
                children=[build_structured_evidence_preview_panel()],
            ),
            html.Div(
                className="newsroom-panel newsroom-autolab-panel",
                children=[build_research_autolab_panel()],
            ),
            html.Div(className="newsroom-panel", children=[html.Div("Trusted Source Registry", className="newsroom-panel-title"), html.Div(_load_source_cards(), className="newsroom-source-grid")]),
        ],
    )

# The v23.3 "Newsroom Auto Lab Render Removal" block was DELETED on 2026-11-27.
#
# It monkey-patched every build/layout/tab/page/render/newsroom callable in this
# module's globals() at import time, passing each return value through a cleaner
# that deleted any component whose id or className contained "autolab" - and any
# short text node mentioning "auto lab". That stripped the Research Autolab panel
# from the rendered tree while its 12 callbacks stayed registered, producing a
# fully-wired dead feature, and it was a landmine for any future component or
# help string using those words.
#
# The owner's decision was to RESTORE the panel, so the block is gone and
# build_research_autolab_panel() renders normally from its declaration above.
# See bd ReEquity-0ih.8. Do not reintroduce import-time layout rewriting:
# AGENTS.md rule 1 (no appended wiring blocks) and rule 6 (two mechanisms is a
# bug) both forbid it. To hide a panel, delete the lines that add it.
