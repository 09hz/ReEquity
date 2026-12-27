"""Research Loop controls panel: callback registration.

Moved out of the ``_v24_9_1_*`` block in ``Live/app.py`` with its behaviour
unchanged (bd ReEquity-0e6). See ``ui.py`` for why the panel no longer finds
its host by walking the layout.

The run callback writes to Quant Schema and bumps the Quant Dashboard's
refresh counter so the new rows appear. It is simulation only - the config
below pins ``mode="simulation_only"``, and nothing here places an order
(bd ReEquity-8ez).
"""

from __future__ import annotations

from dash import Input, Output, State, html

from services.quant_dashboard.ui import (
    find_repo_root,
    is_proxy_evaluation_source,
    render_evaluation_source,
)
from services.research_loop.models import ResearchLoopConfig
from services.research_loop.orchestrator import (
    NO_REAL_BARS_STATUS,
    no_real_bars_message,
    run_research_loop,
)
from services.research_loop.ui import (
    BACKENDS,
    DEFAULT_THEME,
    EVALUATION_MODES,
    parse_symbols,
)

__all__ = [
    "register_research_loop_callbacks",
    "run_status_message",
    "run_warning_banner",
]

_REGISTERED_FLAG = "_research_loop_callbacks_registered"

MAX_CANDIDATES = 25
MIN_CANDIDATES = 1


def _repo_root_from_store(value) -> str:
    """Prefer the repo root the Quant Dashboard already resolved."""
    if value:
        return str(value)
    return str(find_repo_root())


def top_candidate_row(item) -> html.Tr:
    """One row of the run report's top-candidates table.

    The Source column carries the same PROXY / REAL badge the Experiments
    tables use, so a proxy-scored candidate can never read as a real backtest
    (bd ReEquity-7ti.4).
    """
    source = item.aggregate_metrics.get("evaluation_source")
    return html.Tr(
        [
            html.Td(item.candidate.strategy_name),
            html.Td(item.candidate.strategy_family),
            html.Td(render_evaluation_source(source)),
            html.Td(item.status),
            html.Td(str(item.score)),
            html.Td(str(item.aggregate_metrics.get("avg_sharpe"))),
            html.Td(str(item.aggregate_metrics.get("worst_drawdown"))),
            html.Td(", ".join(item.rejection_reasons[:3])),
        ],
        className="quant-native-row-proxy" if is_proxy_evaluation_source(source) else None,
    )


def run_warning_banner(result):
    """Blocking banner for a run with no real bars, else None.

    bd ReEquity-1nh: without it a no-data run rendered as an ordinary table of
    proxy-scored REJECT rows, which reads like strategies that were tested and
    lost.
    """
    if not result.missing_bars_symbols:
        return None
    return html.Div(
        className="research-loop-blocking-warning",
        role="alert",
        children=[
            html.Strong("NO REAL BARS — results blocked. "),
            html.Span(no_real_bars_message(result.missing_bars_symbols)),
        ],
    )


def run_status_message(result) -> str:
    """The one-line status shown next to the Run button."""
    if result.status == NO_REAL_BARS_STATUS:
        return (
            f"BLOCKED: no real bars for {', '.join(result.missing_bars_symbols)}. "
            f"The {len(result.candidates)} candidates below are proxy-scored, not backtested; "
            "cache the bars via Auto Lab and rerun."
        )
    return (
        f"Research loop complete. Status={result.status}; "
        f"candidates={len(result.candidates)}; survivors={len(result.survivors)}. "
        "Experiments refresh triggered."
    )


def register_research_loop_callbacks(app) -> None:
    """Register the Research Loop run callback, once per app."""
    if getattr(app, _REGISTERED_FLAG, False):
        return

    @app.callback(
        Output("research-loop-run-status", "children"),
        Output("research-loop-last-report", "children"),
        Output("quant-dashboard-native-refresh", "n_clicks"),
        Input("research-loop-run-button", "n_clicks"),
        State("research-loop-theme", "value"),
        State("research-loop-symbols", "value"),
        State("research-loop-max-candidates", "value"),
        State("research-loop-backend", "value"),
        State("research-loop-evaluation-mode", "value"),
        State("quant-dashboard-native-repo-root", "data"),
        State("quant-dashboard-native-refresh", "n_clicks"),
        prevent_initial_call=True,
    )
    def run_loop_from_browser(
        n_clicks,
        theme,
        symbols_text,
        max_candidates,
        backend,
        evaluation_mode,
        repo_root,
        current_refresh_clicks,
    ):
        if not n_clicks:
            return "Ready.", "", current_refresh_clicks or 0

        symbols = parse_symbols(symbols_text)
        backend = backend if backend in BACKENDS else "sqlite"
        # Guard the same way as backend: evaluation_pipeline.py degrades an
        # unrecognised mode to proxy scoring with only a warning, so an
        # invalid value here would silently change what the run means.
        if evaluation_mode not in EVALUATION_MODES:
            evaluation_mode = "hybrid_safe"
        try:
            max_candidates = int(max_candidates or 10)
        except (TypeError, ValueError):
            max_candidates = 10
        max_candidates = max(MIN_CANDIDATES, min(max_candidates, MAX_CANDIDATES))

        config = ResearchLoopConfig(
            theme=str(theme or DEFAULT_THEME).strip() or DEFAULT_THEME,
            symbols=symbols,
            max_candidates=max_candidates,
            max_loops=1,
            min_trades=10,
            max_drawdown_vs_buy_hold=ResearchLoopConfig.max_drawdown_vs_buy_hold,
            min_sharpe=0.25,
            backend=backend,
            mode="simulation_only",
            evaluation_mode=evaluation_mode,
            timeframe="1d",
            repo_root=_repo_root_from_store(repo_root),
        )

        try:
            result = run_research_loop(config)
        except Exception as exc:
            status = f"Research loop failed: {type(exc).__name__}: {exc}"
            return status, html.Pre(status), current_refresh_clicks or 0

        ranked = sorted(result.evaluations, key=lambda item: item.score, reverse=True)
        top_rows = [top_candidate_row(item) for item in ranked[:5]]

        banner = run_warning_banner(result)
        report_children = [
            *([banner] if banner is not None else []),
            html.Div(
                className="research-loop-summary",
                children=[
                    html.Div(f"Loop ID: {result.loop_id}"),
                    html.Div(f"Status: {result.status}"),
                    html.Div(f"Evaluation basis: {result.evaluation_basis}"),
                    html.Div(f"Candidates: {len(result.candidates)}"),
                    html.Div(f"Survivors: {len(result.survivors)}"),
                    html.Div(f"Quant persist: {result.quant_persist_status}"),
                ],
            ),
            html.Div(
                className="research-loop-report-paths",
                children=[
                    html.Div("Report JSON: " + str(result.report_paths.get("json", ""))),
                    html.Div("Report Markdown: " + str(result.report_paths.get("markdown", ""))),
                    html.Div("Memory feedback: " + str(result.feedback_path)),
                ],
            ),
            html.Table(
                className="research-loop-top-table",
                children=[
                    html.Thead(
                        html.Tr([
                            html.Th("Strategy"),
                            html.Th("Family"),
                            html.Th("Source"),
                            html.Th("Status"),
                            html.Th("Score"),
                            html.Th("Avg Sharpe"),
                            html.Th("Worst DD"),
                            html.Th("Reasons"),
                        ])
                    ),
                    html.Tbody(top_rows),
                ],
            ),
        ]

        status = run_status_message(result)
        return status, report_children, int(current_refresh_clicks or 0) + 1

    setattr(app, _REGISTERED_FLAG, True)
