from __future__ import annotations

from dash import dcc, html
from services.data_catalog.postgres_status_ui import build_postgres_status_panel


ARTIFACT_TYPE_OPTIONS = [
    {"label": "All artifact types", "value": ""},
    {"label": "Market Memory packets", "value": "market_memory_packet"},
    {"label": "Market Memory reports", "value": "market_memory_report"},
    {"label": "Backtest results", "value": "backtest_result"},
    {"label": "Walk-forward results", "value": "walk_forward_result"},
    {"label": "Universe runs", "value": "universe_run"},
    {"label": "Strategy results", "value": "strategy_result"},
    {"label": "Markdown reports", "value": "markdown_report"},
    {"label": "JSON exports", "value": "json_export"},
    {"label": "CSV exports", "value": "csv_export"},
    {"label": "Diagnostics", "value": "diagnostic_report"},
    {"label": "Newsroom exports", "value": "newsroom_export"},
    {"label": "SQLite databases", "value": "sqlite_database"},
    {"label": "Other data files", "value": "data_file"},
]


EXTENSION_OPTIONS = [
    {"label": "All extensions", "value": ""},
    {"label": "Markdown", "value": "md"},
    {"label": "JSON", "value": "json"},
    {"label": "CSV", "value": "csv"},
    {"label": "SQLite", "value": "sqlite"},
    {"label": "Text", "value": "txt"},
]


def build_data_library_layout():
    """Build the Data Library panel.

    Research/simulation only. This UI only reads catalog metadata and previews.
    It never moves/deletes files and never places orders.
    """
    return html.Div(
        id="data-library-root",
        className="data-library-root",
        children=[
            dcc.Store(id="data-library-artifacts-store", storage_type="memory"),
            # The Rescan button starts a background job instead of scanning on
            # the callback thread (bd ReEquity-5ut.7). These three carry it:
            # the job id and its last snapshot, the poll that drives progress,
            # and a trigger the poll bumps once so the artifact table reloads
            # exactly when the scan finishes. The trigger is the repo's
            # separate-render-from-metrics convention (AGENTS.md) -- without it
            # the poll and the table-refresh callback would both own
            # #data-library-status.
            dcc.Store(id="data-library-scan-job-store", storage_type="memory"),
            dcc.Store(id="data-library-catalog-refresh-trigger", storage_type="memory"),
            # Starts enabled on purpose (bd ReEquity-guc): the first tick asks
            # the scan manager whether a scan is already running -- one started
            # before this tab was reloaded or reopened -- and reattaches to it.
            # With nothing running the poll disables itself on that tick. The
            # job store stays memory-backed: the manager, not the browser, is
            # the record of what is running, and a finished scan needs nothing
            # collected beyond the table reload that happens on load anyway.
            dcc.Interval(
                id="data-library-scan-poll",
                interval=1000,
                disabled=False,
            ),
            html.Div(
                className="data-library-header",
                children=[
                    html.Div(
                        children=[
                            html.H2("Data Library", className="data-library-title"),
                            html.P(
                                "Browse Markdown, JSON, and CSV artifacts indexed by the Data Catalog.",
                                className="data-library-muted",
                            ),
                        ]
                    ),
                    html.Div("Research / simulation only", className="data-library-badge"),
                ],
            ),
            html.Div(
                className="data-library-toolbar",
                children=[
                    html.Button(
                        "Refresh Catalog",
                        id="data-library-refresh-btn",
                        n_clicks=0,
                        className="data-library-button",
                    ),
                    html.Button(
                        "Rescan Live/data",
                        id="data-library-scan-btn",
                        n_clicks=0,
                        className="data-library-button",
                    ),
                    html.Button(
                        "Cancel scan",
                        id="data-library-scan-cancel-btn",
                        n_clicks=0,
                        className="data-library-button",
                        disabled=True,
                    ),
                    html.Div(
                        className="data-library-field",
                        children=[
                            html.Label("Artifact type", className="surfaceTextWhite"),
                            dcc.Dropdown(
                                id="data-library-artifact-type-filter",
                                options=ARTIFACT_TYPE_OPTIONS,
                                value="",
                                clearable=False,
                                className="data-library-dropdown",
                            ),
                        ],
                    ),
                    html.Div(
                        className="data-library-field data-library-small-field",
                        children=[
                            html.Label("Extension", className="surfaceTextWhite"),
                            dcc.Dropdown(
                                id="data-library-extension-filter",
                                options=EXTENSION_OPTIONS,
                                value="",
                                clearable=False,
                                className="data-library-dropdown",
                            ),
                        ],
                    ),
                    html.Div(
                        className="data-library-field",
                        children=[
                            html.Label("Search", className="surfaceTextWhite"),
                            dcc.Input(
                                id="data-library-search-input",
                                type="text",
                                placeholder="symbol, theme, filename, path, tag...",
                                debounce=True,
                                className="data-library-input",
                            ),
                        ],
                    ),
                    html.Div(
                        className="data-library-field data-library-small-field",
                        children=[
                            html.Label("Limit", className="surfaceTextWhite"),
                            dcc.Input(
                                id="data-library-limit-input",
                                type="number",
                                value=100,
                                min=10,
                                max=500,
                                step=10,
                                debounce=True,
                                className="data-library-input",
                            ),
                        ],
                    ),
                ],
            ),
            html.Div(id="data-library-status", className="data-library-muted"),
            html.Div(
                id="data-library-scan-progress",
                className="data-library-muted",
                children="No scan running.",
            ),
            html.Div(
                className="data-library-main",
                children=[
                    html.Div(
                        className="data-library-left",
                        children=[
                            html.H3("Cataloged artifacts", className="surfaceTextWhite"),
                            dcc.Dropdown(
                                id="data-library-artifact-select",
                                options=[],
                                value=None,
                                placeholder="Select an artifact to preview...",
                                className="data-library-dropdown",
                            ),
                            html.Div(id="data-library-results-table", className="data-library-results"),
                        ],
                    ),
                    html.Div(
                        className="data-library-right",
                        children=[
                            html.H3("Preview", className="surfaceTextWhite"),
                            dcc.Markdown(
                                id="data-library-preview",
                                className="data-library-preview",
                                children=(
                                    "Select an artifact to preview Markdown, JSON, or CSV catalog data.\n\n"
                                    "Use **Rescan Live/data** after generating new backtests, packets, or reports."
                                ),
                            ),
                        ],
                    ),
                ],
            ),
            build_postgres_status_panel(),
        ],
    )

# The v24.1 PostgreSQL Status Panel integration block was DELETED here
# (bd ReEquity-68o.3). It rebound the module-level name
# build_data_library_layout to a wrapper that called the original, walked the
# returned tree looking for #data-library-postgres-status-panel, and appended
# the panel if it was absent - one of four stacked wrappers around one panel.
#
# The panel is now an ordinary child in the layout above, which is why the
# tree-walking duplicate check is gone too: a declared child cannot be added
# twice, so there is nothing to detect.
#
# Its try/except was not protecting anything. postgres_status_ui imports only
# dash, and psycopg is imported lazily inside the service functions, so the
# import it guarded cannot fail on a SQLite-only install. What the except did
# do was swallow real errors into a printed line while leaving the unwrapped
# original bound - the panel would silently vanish and the app would look
# healthy (AGENTS.md: a substantially broken app looks like a working one).
# Registration failures now surface through STARTUP_HEALTH.guard in app.py.
