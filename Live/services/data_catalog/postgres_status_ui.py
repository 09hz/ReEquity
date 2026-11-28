from __future__ import annotations

from dash import dcc, html


def build_postgres_status_panel():
    return html.Div(
        id="data-library-postgres-status-panel",
        className="data-library-postgres-panel",
        children=[
            html.H3("PostgreSQL Research Database", className="surfaceTextWhite"),
            html.P(
                "Check, set up, migrate, and ingest the optional PostgreSQL backend. "
                "Passwords typed here are used for the current request only and are not saved.", className="data-library-muted"
            ),
            html.Details(
                open=False,
                children=[
                    html.Summary("Connection settings", className="surfaceTextWhite"),
                    html.Div(
                        className="data-library-pg-grid",
                        children=[
                            html.Label("Host", className="surfaceTextWhite"),
                            dcc.Input(id="data-library-pg-host", type="text", value="localhost"),
                            html.Label("Port", className="surfaceTextWhite"),
                            dcc.Input(id="data-library-pg-port", type="number", value=5432),
                            html.Label("Database", className="surfaceTextWhite"),
                            dcc.Input(id="data-library-pg-database", type="text", value="algotrader"),
                            html.Label("Schema", className="surfaceTextWhite"),
                            dcc.Input(id="data-library-pg-schema", type="text", value="algotrader", className="textColor"),
                            html.Label("App user", className="surfaceTextWhite"),
                            dcc.Input(id="data-library-pg-app-user", type="text", value="algotrader_app"),
                            html.Label("App password", className="surfaceTextWhite"),
                            dcc.Input(
                                id="data-library-pg-app-password",
                                type="password",
                                value="",
                                placeholder="Type app-user password",
                                debounce=True,
                            ),
                        ],
                    ),
                ],
            ),
            html.Details(
                open=False,
                children=[
                    html.Summary(
                        "Set up / repair database (command line)",
                        className="surfaceTextWhite",
                    ),
                    html.P(
                        "Creating the database and role requires the PostgreSQL "
                        "superuser password, which is deliberately NOT accepted "
                        "here — a browser form sends it in the callback payload, "
                        "where it can reach devtools and server logs.",
                        className="data-library-muted",
                    ),
                    html.P(
                        "Provision from a terminal instead:",
                        className="data-library-muted",
                    ),
                    html.Pre(
                        "python -m services.data_catalog.postgres_provision --help",
                        className="data-library-muted",
                    ),
                    html.P(
                        "ReEquity is local-first and runs fully on SQLite with no "
                        "PostgreSQL. This panel is only for operators who "
                        "deliberately opted in.",
                        className="data-library-muted",
                    ),
                ],
            ),
            html.Div(
                className="data-library-postgres-controls",
                children=[
                    html.Button("Check PostgreSQL", id="data-library-pg-check-btn", n_clicks=0),
                    html.Button("Test Typed Credentials", id="data-library-pg-test-typed-btn", n_clicks=0),
                    html.Button("Ingest JSON/CSV to PostgreSQL", id="data-library-pg-ingest-btn", n_clicks=0),
                    html.Label("Max JSON bytes"),
                    dcc.Input(
                        id="data-library-pg-max-json-bytes",
                        type="number",
                        value=5242880,
                        min=1024,
                        step=1024,
                    ),
                    html.Label("Max CSV rows per file"),
                    dcc.Input(
                        id="data-library-pg-max-csv-rows",
                        type="number",
                        value=5000,
                        min=1,
                        step=100,
                    ),
                ],
            ),
            html.Div(id="data-library-pg-setup-output", className="data-library-pg-mini-table"),
            html.Div(id="data-library-pg-status-output", className="data-library-pg-mini-table"),
            html.Div(id="data-library-pg-table-counts", className="data-library-pg-mini-table"),
            html.Div(id="data-library-pg-last-run", className="data-library-pg-mini-table"),
            html.Div(id="data-library-pg-skipped-summary", className="data-library-pg-mini-table"),
        ],
    )
