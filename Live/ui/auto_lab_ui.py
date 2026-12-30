from __future__ import annotations

from dash import dcc, html

from ui.figures import FIGURE_CLASS, figure_class, signed


def _date_input(component_id: str, label: str, value: str):
    return html.Div(
        [
            html.Label(label, htmlFor=component_id, className="autolab-label"),
            dcc.Input(id=component_id, value=value, className="autolab-input", debounce=True),
        ]
    )


def _number_input(
    component_id: str, label: str, value, min_value=None, max_value=None, step=1, wrapper_class=None
):
    return html.Div(
        **({"className": wrapper_class} if wrapper_class else {}),
        children=[
            html.Label(label, htmlFor=component_id, className="autolab-label"),
            dcc.Input(
                id=component_id,
                type="number",
                value=value,
                min=min_value,
                max=max_value,
                step=step,
                debounce=False,
                className="autolab-input field-num",
            ),
        ]
    )


def build_auto_lab_progress_children(label: str, snapshot: dict | None = None):
    state = dict(snapshot or {})
    status = str(state.get("status") or "idle").lower()
    percent = max(0.0, min(100.0, float(state.get("percent") or 0.0)))
    stage = str(state.get("stage") or "idle").replace("_", " ").title()
    message = str(state.get("message") or "Ready.")
    return html.Div(
        className=f"autolab-progress-panel autolab-progress-{status}",
        children=[
            html.Div(
                className="autolab-progress-head",
                children=[
                    html.Span(label, className="autolab-progress-label"),
                    html.Span(f"{percent:.0f}%", className="autolab-progress-percent"),
                ],
            ),
            html.Div(
                className="autolab-progress-track",
                role="progressbar",
                **{
                    "aria-label": f"{label} progress",
                    "aria-valuemin": 0,
                    "aria-valuemax": 100,
                    "aria-valuenow": round(percent, 2),
                },
                children=html.Div(
                    className="autolab-progress-fill",
                    style={"width": f"{percent:.2f}%"},
                ),
            ),
            html.Div(
                className="autolab-progress-detail",
                children=[
                    html.Span(stage, className="autolab-progress-stage"),
                    html.Span(message, className="autolab-progress-message"),
                ],
            ),
        ],
    )


#: Theme run defaults (bd ReEquity-3d0.7). Symbols come from the shared
#: "Symbols" input and capital from the Auto Lab capital controls.
THEME_RUN_DEFAULT_THEME = "AI infrastructure semiconductors"
THEME_RUN_DEFAULT_CANDIDATES = 5
THEME_RUN_MAX_CANDIDATES = 25


def build_theme_run_card() -> html.Div:
    """The Theme run mode's controls and report area.

    Replaced the Research Loop panel that sat on the Experiments tab (bd
    ReEquity-3d0.7): Experiments is a read-only results browser, and the run
    now happens here, on Auto Lab's own engine path.
    """
    return html.Div(
        className="autolab-card autolab-theme-card",
        children=[
            html.H3("Theme run", className="surfaceTextWhite"),
            html.Div(
                "Generates candidates from five strategy families for a theme, backtests each on the "
                "cached bars of every symbol above, gates them on drawdown relative to each symbol's "
                "buy-and-hold, and stores the run in Experiments. Never downloads bars.",
                className="autolab-help",
            ),
            html.Div(
                className="autolab-two-col",
                children=[
                    html.Div(
                        [
                            html.Label("Theme", htmlFor="main-autolab-theme-input", className="autolab-label"),
                            dcc.Input(
                                id="main-autolab-theme-input",
                                value=THEME_RUN_DEFAULT_THEME,
                                className="autolab-input field-lg",
                                debounce=True,
                            ),
                        ]
                    ),
                    _number_input(
                        "main-autolab-theme-max-candidates",
                        "Candidates",
                        THEME_RUN_DEFAULT_CANDIDATES,
                        1,
                        THEME_RUN_MAX_CANDIDATES,
                        1,
                    ),
                ],
            ),
            html.Div(
                className="autolab-action-row",
                children=[
                    html.Button(
                        "Run Theme",
                        id="main-autolab-run-theme",
                        n_clicks=0,
                        className="autolab-button",
                    ),
                ],
            ),
            html.Div(
                id="main-autolab-theme-status",
                className="autolab-status",
                children="Ready. A Theme run is simulation only and writes its results to Experiments.",
            ),
            html.Div(id="main-autolab-theme-report", className="autolab-theme-report"),
        ],
    )


def theme_run_banner(result):
    """Blocking banner for a run with no real bars, else None.

    bd ReEquity-1nh: without it a blocked run reads like an ordinary result.
    """
    if not result.missing_bars_symbols:
        return None
    from services.ai.auto_lab_orchestrator.theme_reports import no_real_bars_message

    return html.Div(
        className="autolab-theme-blocking-warning",
        role="alert",
        children=[
            html.Strong("NO REAL BARS — run blocked. "),
            html.Span(no_real_bars_message(result.missing_bars_symbols)),
        ],
    )


def theme_run_status_message(result) -> str:
    """The one-line status shown under the Run Theme button."""
    from services.ai.auto_lab_orchestrator.theme_models import NO_REAL_BARS_STATUS

    if result.status == NO_REAL_BARS_STATUS:
        return (
            f"BLOCKED: no real bars for {', '.join(result.missing_bars_symbols)}. "
            f"None of the {len(result.candidates)} candidates was backtested; "
            "cache the bars and rerun."
        )
    return (
        f"Theme run complete. Status={result.status}; "
        f"candidates={len(result.candidates)}; survivors={len(result.survivors)}. "
        "Open Experiments to browse the stored run."
    )


def theme_candidate_row(item) -> html.Tr:
    """One row of the run report's candidate table.

    The Source column carries the Experiments tab's provenance badge, so a
    candidate the engine never ran can never read as a backtest result.
    """
    from services.experiments.ui import render_evaluation_source

    metrics = item.aggregate_metrics
    return html.Tr(
        [
            html.Td(item.candidate.name),
            html.Td(item.candidate.family),
            html.Td(render_evaluation_source(metrics.get("evaluation_source"))),
            html.Td(item.status),
            html.Td(
                "" if item.score is None else str(item.score),
                className=FIGURE_CLASS,
            ),
            # Return and drawdown carry their sign in the text as well as in
            # the colour (bd ReEquity-3d0.8); a metric the run never produced
            # is written "--" rather than becoming a 0.00.
            html.Td(
                signed(metrics.get("avg_total_return", "")),
                className=figure_class(metrics.get("avg_total_return", "")),
            ),
            html.Td(
                signed(metrics.get("worst_drawdown", "")),
                className=figure_class(metrics.get("worst_drawdown", "")),
            ),
            html.Td(", ".join(item.rejection_reasons[:3])),
        ]
    )


def render_theme_run_report(result) -> list:
    """Banner, summary, report paths and the candidate table for one run."""
    banner = theme_run_banner(result)
    return [
        *([banner] if banner is not None else []),
        html.Div(
            className="autolab-theme-summary",
            children=[
                html.Div(f"Run ID: {result.run_id}"),
                html.Div(f"Status: {result.status}"),
                html.Div(f"Evaluation basis: {result.evaluation_basis}"),
                html.Div(f"Candidates: {len(result.candidates)}"),
                html.Div(f"Survivors: {len(result.survivors)}"),
                html.Div(f"Quant persist: {result.quant_persist_status}"),
            ],
        ),
        html.Pre(
            "\n".join(
                [
                    f"Report JSON: {result.report_paths.get('json', '')}",
                    f"Report Markdown: {result.report_paths.get('markdown', '')}",
                    f"Memory feedback: {result.feedback_path}",
                ]
            ),
            className="autolab-path-box",
        ),
        html.Table(
            className="autolab-theme-table",
            children=[
                html.Thead(
                    html.Tr(
                        [
                            html.Th("Strategy"),
                            html.Th("Family"),
                            html.Th("Source"),
                            html.Th("Status"),
                            html.Th("Score"),
                            html.Th("Avg return"),
                            html.Th("Worst DD"),
                            html.Th("Reasons"),
                        ]
                    )
                ),
                html.Tbody([theme_candidate_row(item) for item in result.ranked()]),
            ],
        ),
    ]


def _theme_candidate_count(value) -> int:
    try:
        count = int(value or THEME_RUN_DEFAULT_CANDIDATES)
    except (TypeError, ValueError):
        count = THEME_RUN_DEFAULT_CANDIDATES
    return max(1, min(count, THEME_RUN_MAX_CANDIDATES))


def register_theme_run_callbacks(app) -> None:
    """Register the Run Theme callback. Called from register_auto_lab_main_callbacks.

    Synchronous, as the Research Loop run was: a Theme run over the default
    three symbols takes seconds. It is deliberately not a job-manager kind,
    which would reshape the Universe/Walk-Forward polling callback.
    """
    from dash import Input, Output, State

    @app.callback(
        Output("main-autolab-theme-status", "children"),
        Output("main-autolab-theme-report", "children"),
        Input("main-autolab-run-theme", "n_clicks"),
        State("main-autolab-theme-input", "value"),
        State("main-autolab-symbols", "value"),
        State("main-autolab-theme-max-candidates", "value"),
        State("main-autolab-capital-store", "data"),
        prevent_initial_call=True,
    )
    def run_theme_from_browser(n_clicks, theme, symbols_text, max_candidates, capital_store):
        from services.ai.auto_lab_orchestrator.capital_controls import normalize_capital_with_warnings
        from services.ai.auto_lab_orchestrator.symbols import normalize_symbols
        from services.ai.auto_lab_orchestrator.theme_models import ThemeRunConfig
        from services.ai.auto_lab_orchestrator.theme_runner import run_theme

        if not n_clicks:
            return "Ready.", ""
        capital, _warnings = normalize_capital_with_warnings(
            initial_cash=(capital_store or {}).get("initial_cash"),
            target_cash=(capital_store or {}).get("target_cash"),
            cash_exposure_pct=(capital_store or {}).get("cash_exposure_pct"),
            sizing_mode=(capital_store or {}).get("sizing_mode"),
        )
        config = ThemeRunConfig(
            theme=str(theme or "").strip() or THEME_RUN_DEFAULT_THEME,
            symbols=normalize_symbols(symbols_text),
            max_candidates=_theme_candidate_count(max_candidates),
            initial_cash=capital.initial_cash,
            target_cash=capital.target_cash,
            sizing_mode=capital.sizing_mode,
            cash_exposure_pct=capital.cash_exposure_pct,
        )
        if not config.normalized_symbols():
            # bd ReEquity-2e8: say the value was rejected, not just "enter one".
            return (
                "No usable symbol in the Symbols box, so no Theme run was started. "
                "Enter tickers such as AMD,NVDA.",
                "",
            )
        try:
            result = run_theme(config)
        except Exception as exc:
            message = f"Theme run failed: {type(exc).__name__}: {exc}"
            return message, html.Pre(message)
        return theme_run_status_message(result), render_theme_run_report(result)


def build_auto_lab_tab() -> html.Div:
    """Build the main-app AI Auto Lab tab.

    Research/simulation only. Paper review controls never create orders.
    """
    return html.Div(
        className="autolab-shell",
        children=[
            html.Div(
                className="autolab-header",
                children=[
                    html.Div(
                        [
                            html.H2("AI Auto Lab", className="autolab-title"),
                            html.P(
                                "Multi-symbol research, AI symbol discovery, walk-forward validation, overfit warnings, capital assumptions, and strategy scripts.",
                                className="autolab-subtitle",
                            ),
                        ]
                    ),
                    html.Div("Research / simulation only", className="autolab-pill"),
                ],
            ),
            html.Div(
                className="autolab-safety-banner",
                children=[
                    html.Strong("Safety: "),
                    "No live orders, no broker connection, no automatic PaperBroker orders, no account credentials, and no financial advice. "
                    "Paper review only activates local limits; every simulated order still requires a manual action in Paper Trading.",
                ],
            ),
            dcc.Store(
                id="main-autolab-discovery-store",
                data={"seed_symbols": [], "seen_symbols": [], "last_suggested": [], "theme": ""},
                storage_type="session",
            ),
            dcc.Store(
                id="main-autolab-capital-store",
                data={
                    "initial_cash": 12000.0,
                    "target_cash": 24000.0,
                    "cash_exposure_pct": 95.0,
                    "sizing_mode": "percent_cash_exposure",
                },
                storage_type="session",
            ),
            html.Div(
                className="autolab-grid autolab-grid-controls",
                children=[
                    html.Div(
                        className="autolab-card autolab-settings-universe",
                        children=[
                            html.H3("Universe settings", className="surfaceTextWhite"),
                            html.Label("Symbols", htmlFor="main-autolab-symbols", className="autolab-label"),
                            dcc.Input(
                                id="main-autolab-symbols",
                                value="AMD,NVDA,MSFT,AAPL,TSLA",
                                className="autolab-input",
                                debounce=True,
                            ),
                            html.Div(
                                "Comma-separated symbols. AI Symbol Discovery can replace/expand this list before you run tests.",
                                className="autolab-help",
                            ),
                            html.Div(
                                className="autolab-two-col",
                                children=[
                                    _date_input("main-autolab-universe-start", "Universe start", "2020-01-01"),
                                    _date_input("main-autolab-universe-end", "Universe end", "2025-12-31"),
                                ],
                            ),
                        ],
                    ),
                    html.Div(
                        className="autolab-card autolab-settings-discovery",
                        children=[
                            html.H3("AI Symbol Discovery", className="surfaceTextWhite"),
                            html.Label("Theme / focus", htmlFor="main-autolab-discovery-theme", className="autolab-label"),
                            dcc.Input(
                                id="main-autolab-discovery-theme",
                                value="semiconductors, AI infrastructure, liquid large caps",
                                className="autolab-input",
                                debounce=True,
                            ),
                            html.Div(
                                className="autolab-two-col",
                                children=[
                                    _number_input("main-autolab-discovery-max-symbols", "Max symbols", 10, 1, 30, 1),
                                    html.Div(
                                        [
                                            html.Label(
                                                "Action", htmlFor="main-autolab-suggest-symbols", className="autolab-label"
                                            ),
                                            html.Button(
                                                "Suggest Symbols",
                                                id="main-autolab-suggest-symbols",
                                                n_clicks=0,
                                                className="autolab-button autolab-button-secondary autolab-full-width",
                                            ),
                                        ]
                                    ),
                                ],
                            ),
                            html.Div(
                                "Suggests symbols to test; it does not recommend trades.",
                                className="autolab-help",
                            ),
                        ],
                    ),
                    html.Div(
                        className="autolab-card autolab-settings-walk-forward",
                        children=[
                            html.H3("Walk-forward settings", className="surfaceTextWhite"),
                            html.Div(
                                className="autolab-two-col",
                                children=[
                                    _date_input("main-autolab-train-start", "Train start", "2020-01-01"),
                                    _date_input("main-autolab-train-end", "Train end", "2023-12-31"),
                                    _date_input("main-autolab-test-start", "Test start", "2024-01-01"),
                                    _date_input("main-autolab-test-end", "Test end", "2025-12-31"),
                                ],
                            ),
                            html.Div(
                                className="autolab-two-col",
                                children=[
                                    _number_input("main-autolab-holdout-pct", "Final untouched holdout %", 20, 5, 50, 5),
                                    _number_input("main-autolab-rolling-windows", "Test 3 rolling windows", 3, 1, 12, 1),
                                    _number_input("main-autolab-rolling-commission", "Stress commission / order", 1, 0, None, 0.25),
                                    _number_input("main-autolab-rolling-slippage", "Stress slippage (bps)", 5, 0, 100, 0.5),
                                ],
                            ),
                            html.Div(
                                "The final slice is excluded from Tests 2 and 3, then used once for promotion Test 4. Test 3 keeps each selected strategy fixed and reruns it across the remaining unseen period with stricter trading costs.",
                                className="autolab-help",
                            ),
                        ],
                    ),
                    html.Div(
                        className="autolab-card autolab-settings-capital",
                        children=[
                            html.H3("Capital assumptions", className="surfaceTextWhite"),
                            html.Div(
                                className="autolab-two-col",
                                children=[
                                    # Full card width: a half column left 54px of text
                                    # room, and these hold up to 100,000,000.
                                    # step="any": with min=1 a step of 100 made every
                                    # round amount (the defaults too) :invalid and red
                                    # (bd ReEquity-k4h); the normalizer is the real guard.
                                    _number_input(
                                        "main-autolab-initial-cash", "Starting cash", 12000, 1, 100000000, "any",
                                        wrapper_class="autolab-cash-field",
                                    ),
                                    _number_input(
                                        "main-autolab-target-cash", "Target cash", 24000, 1, 100000000, "any",
                                        wrapper_class="autolab-cash-field",
                                    ),
                                ],
                            ),
                            html.Div(
                                className="autolab-two-col",
                                children=[
                                    _number_input("main-autolab-cash-exposure", "Cash exposure %", 95, 1, 100, 1),
                                    _number_input("main-autolab-top-n", "Top N validation", 3, 1, 20, 1),
                                ],
                            ),
                            html.Label("Sizing mode", htmlFor="main-autolab-sizing-mode", className="autolab-label"),
                            dcc.Dropdown(
                                id="main-autolab-sizing-mode",
                                options=[
                                    {"label": "Percent cash exposure", "value": "percent_cash_exposure"},
                                    {"label": "Fixed quantity", "value": "fixed_quantity"},
                                    {"label": "Max affordable shares", "value": "max_affordable_shares"},
                                ],
                                value="percent_cash_exposure",
                                clearable=False,
                                className="autolab-dropdown",
                            ),
                            html.Div(
                                "Starting/target cash are simulated research assumptions, not real account values.",
                                className="autolab-help",
                            ),
                        ],
                    ),
                    html.Div(
                        className="autolab-card autolab-settings-limits",
                        children=[
                            html.H3("Run limits", className="surfaceTextWhite"),
                            html.Div(
                                className="autolab-two-col",
                                children=[
                                    _number_input("main-autolab-max-runs", "Max runs / symbol", 20, 1, 200, 1),
                                    _number_input("main-autolab-max-mutations", "Max mutations", 4, 1, 50, 1),
                                ],
                            ),
                            html.Div(
                                "Keep these low for fast UI tests. Increase only when you want deeper research runs.",
                                className="autolab-help",
                            ),
                        ],
                    ),
                ],
            ),
            html.Div(
                className="autolab-action-row",
                children=[
                    html.Button(
                        "Run Universe Auto Lab",
                        id="main-autolab-run-universe",
                        n_clicks=0,
                        className="autolab-button",
                    ),
                    html.Button(
                        "Run Walk-Forward Validation",
                        id="main-autolab-run-walk-forward",
                        n_clicks=0,
                        className="autolab-button",
                    ),
                    html.Button(
                        "Refresh Latest Reports",
                        id="main-autolab-refresh",
                        n_clicks=0,
                        className="autolab-button",
                    ),
                ],
            ),
            dcc.Store(
                id="main-autolab-job-store",
                data={"job_id": "", "status": "idle", "consumed": True},
                storage_type="memory",
            ),
            html.Div(
                className="autolab-progress-grid",
                children=[
                    html.Div(
                        id="main-autolab-universe-progress",
                        children=build_auto_lab_progress_children("Universe Auto Lab"),
                    ),
                    html.Div(
                        id="main-autolab-walk-forward-progress",
                        children=build_auto_lab_progress_children("Walk-Forward Validation"),
                    ),
                ],
            ),
            build_theme_run_card(),
            html.Div(
                className="autolab-card autolab-capital-card",
                children=[
                    html.H3("Current capital assumptions", className="surfaceTextWhite"),
                    html.Div(
                        id="main-autolab-capital-summary",
                        className="autolab-capital-summary-html",
                        children=[
                            html.H4("Simulated capital assumptions"),
                            html.Ul(
                                [
                                    html.Li("Starting cash: $12,000.00"),
                                    html.Li("Target cash: $24,000.00"),
                                    html.Li("Target return needed: 100.00%"),
                                    html.Li("Cash exposure: 95.00%"),
                                    html.Li("Sizing mode: percent_cash_exposure"),
                                ]
                            ),
                            html.Strong("Research/simulation only. These are not real account balances."),
                        ],
                    ),
                ],
            ),
            html.Div(
                className="autolab-card autolab-paper-review-card",
                children=[
                    dcc.Store(
                        id="main-autolab-paper-review-store",
                        data={"review_status": "inactive", "auto_execute": False},
                        storage_type="session",
                    ),
                    html.H3("Phase 5 Strategy Paper Review", className="surfaceTextWhite"),
                    html.Div(
                        "Only candidates that passed Tests 2, 3, and 4 appear here. Activation loads the candidate's declared indicators and signals into Watch, applies local risk limits, and never submits an order.",
                        className="autolab-help",
                    ),
                    html.Label(
                        "Promoted candidate", htmlFor="main-autolab-paper-review-candidate", className="autolab-label"
                    ),
                    dcc.Dropdown(
                        id="main-autolab-paper-review-candidate",
                        options=[],
                        value=None,
                        placeholder="Run or refresh walk-forward validation",
                        clearable=False,
                        className="autolab-dropdown field-lg",
                    ),
                    html.Div(
                        id="main-autolab-paper-review-preview",
                        children="No promoted candidate is available for paper review.",
                        className="autolab-review-preview",
                    ),
                    html.Div(
                        className="autolab-two-col autolab-review-risk-grid",
                        children=[
                            _number_input("main-autolab-review-max-position", "Max position %", 20, 0.1, 100, 0.1),
                            _number_input("main-autolab-review-max-daily-loss", "Max daily loss %", 2, 0.1, 100, 0.1),
                            _number_input("main-autolab-review-max-drawdown", "Max drawdown %", 10, 0.1, 100, 0.1),
                            _number_input("main-autolab-review-max-orders", "Max orders / day", 10, 1, 10000, 1),
                        ],
                    ),
                    html.Div(
                        className="autolab-action-row",
                        children=[
                            html.Button(
                                "Activate Review + Watch Overlay",
                                id="main-autolab-review-activate",
                                n_clicks=0,
                                className="autolab-button autolab-button-primary",
                            ),
                            html.Button(
                                "Deactivate Review",
                                id="main-autolab-review-deactivate",
                                n_clicks=0,
                                className="autolab-button",
                            ),
                        ],
                    ),
                    html.Div(
                        id="main-autolab-paper-review-status",
                        children="Paper review is inactive.",
                        className="autolab-status",
                    ),
                ],
            ),
            html.Div(
                className="autolab-card",
                children=[
                    html.H3("AI Symbol Discovery Report", className="surfaceTextWhite"),
                    dcc.Markdown(
                        id="main-autolab-discovery-report",
                        children="No symbol discovery run yet. Enter seed symbols/theme and click **Suggest Symbols**.",
                        className="autolab-markdown autolab-markdown-small",
                    ),
                    html.Pre(
                        id="main-autolab-discovery-paths",
                        children="No symbol discovery paths yet.",
                        className="autolab-path-box autolab-path-box-secondary",
                    ),
                ],
            ),
            html.Div(
                className="autolab-card",
                children=[
                    # The heading is the textarea's label: a <label> inside the
                    # <h3>, so the box has an accessible name and looks unchanged.
                    html.H3(
                        html.Label("Command output", htmlFor="main-autolab-command-output"),
                        className="surfaceTextWhite autolab-card-label-title",
                    ),
                    dcc.Textarea(
                        id="main-autolab-command-output",
                        value="Ready. Refresh reports or start a research run.",
                        className="autolab-output",
                    ),
                ],
            ),
            html.Div(
                className="autolab-report-grid autolab-report-grid-wide",
                children=[
                    html.Div(
                        className="autolab-card autolab-report-card",
                        children=[
                            html.H3("Latest Universe Report", className="surfaceTextWhite"),
                            dcc.Markdown(
                                id="main-autolab-universe-report",
                                children="No universe report loaded yet.",
                                className="autolab-markdown",
                            ),
                        ],
                    ),
                    html.Div(
                        className="autolab-card autolab-report-card",
                        children=[
                            html.H3("Latest Walk-Forward Report", className="surfaceTextWhite"),
                            dcc.Markdown(
                                id="main-autolab-walk-forward-report",
                                children="No walk-forward report loaded yet.",
                                className="autolab-markdown",
                            ),
                        ],
                    ),
                ],
            ),
            # The generated scripts are long code listings (each a 70vh pane)
            # read after the reports: collapsed until asked for, which took
            # one viewport off the page (bd ReEquity-m5i).
            html.Div(
                className="autolab-report-grid",
                children=[
                    html.Details(
                        className="autolab-card autolab-report-card autolab-script-card",
                        children=[
                            html.Summary(
                                html.H3("Universe Strategy Script / Algorithm", className="surfaceTextWhite"),
                                className="autolab-script-summary",
                            ),
                            dcc.Markdown(
                                id="main-autolab-universe-script",
                                children="No universe strategy script loaded yet.",
                                className="autolab-markdown autolab-script-markdown",
                            ),
                        ],
                    ),
                    html.Details(
                        className="autolab-card autolab-report-card autolab-script-card",
                        children=[
                            html.Summary(
                                html.H3("Walk-Forward Strategy Script / Algorithm", className="surfaceTextWhite"),
                                className="autolab-script-summary",
                            ),
                            dcc.Markdown(
                                id="main-autolab-walk-forward-script",
                                children="No walk-forward strategy script loaded yet.",
                                className="autolab-markdown autolab-script-markdown",
                            ),
                        ],
                    ),
                ],
            ),
            html.Div(
                className="autolab-card",
                children=[
                    html.H3("Report and script paths", className="surfaceTextWhite"),
                    html.Pre(
                        id="main-autolab-report-paths",
                        children="No report paths loaded yet.",
                        className="autolab-path-box",
                    ),
                    html.Pre(
                        id="main-autolab-script-paths",
                        children="No script paths loaded yet.",
                        className="autolab-path-box autolab-path-box-secondary",
                    ),
                ],
            ),
        ],
    )
