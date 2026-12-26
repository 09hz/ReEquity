"""Quant Dashboard layout and view renderers.

This module is the one implementation of the Quant Dashboard screen.

History worth knowing before editing (bd ReEquity-3d0.1, bd ReEquity-68o.1):

Commit 828355c ("remove legacy standalone and Data Library variants; rebuild
native tab") deleted ``services/data_catalog/quant_dashboard_ui.py`` on
purpose and rebuilt this screen natively per
``docs/patches/v24_8_3_native_quant_dashboard_tab.md`` - no iframe, no second
Dash server on port 8061. But the rebuild was written *inline inside
``Live/app.py``* as a ``_v24_8_3_*`` block, and the older wrapper left behind in
this file kept importing the module that commit had just deleted. So
``build_quant_dashboard_layout()`` raised ``RuntimeError`` on every call, the
tab never rendered from here, and the live screen was the copy in ``app.py``.
That is the "UI was not appearing, so it got called again" bug: two
implementations of one concept, with the working one in the wrong file.

This file now holds that rebuilt implementation, moved out of ``app.py`` with
its behaviour unchanged. The old placeholder wrapper and its 13 empty module
cards are gone with it.

The layout is read-only: it renders what ``queries.load_quant_dashboard()``
returns and never writes. Keep it that way (bd ReEquity-8ez).
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any, Iterable, Mapping, Sequence

from dash import dcc, html

__all__ = [
    "build_quant_dashboard_layout",
    "coerce_payload",
    "find_repo_root",
    "format_cell",
    "is_proxy_evaluation_source",
    "render_counts",
    "render_evaluation_source",
    "render_section_table",
    "render_status",
]

SECTION_TITLES: Mapping[str, str] = {
    "recent_experiments": "Recent Experiments",
    "recent_strategies": "Recent Strategies",
    "best_backtests": "Best Backtests",
    "walk_forward_runs": "Walk-Forward Runs",
    "universe_runs": "Universe Runs",
    "data_quality_events": "Data Quality Events",
}

# Columns shown first, when the rows actually carry them. Anything else in the
# rows is appended after these, and the result is capped at 10 columns.
#
# ``evaluation_source`` is deliberately not in this map: it is placed ahead of
# every section's preferred columns by ``render_section_table`` so the cap can
# never push it out (bd ReEquity-7ti.4). A column missing from this map is not
# dropped, but it can fall outside the cap - which is exactly how provenance
# used to be written by the pipeline yet never shown.
SECTION_PREFERRED_COLUMNS: Mapping[str, Sequence[str]] = {
    "recent_experiments": ["created_at", "experiment_id", "module", "experiment_name", "status"],
    "recent_strategies": ["created_at", "strategy_run_id", "strategy_name", "strategy_family", "symbol", "status"],
    "best_backtests": ["created_at", "backtest_run_id", "symbol", "strategy_name", "sharpe", "total_return", "max_drawdown", "win_rate", "trade_count"],
    "walk_forward_runs": ["created_at", "walk_forward_run_id", "symbol", "strategy_name", "avg_sharpe", "pass_rate", "status"],
    "universe_runs": ["created_at", "universe_run_id", "universe_name", "theme", "selected_count", "status"],
    "data_quality_events": ["created_at", "event_id", "symbol", "severity", "event_type", "message"],
}

MAX_SECTION_COLUMNS = 10

#: Says whether a Research Loop row was scored by the real backtest engine or
#: by the proxy. ``queries`` lifts it out of ``metrics_json``.
EVALUATION_SOURCE_COLUMN = "evaluation_source"

#: The only value that means "the real engine produced this number". Every
#: ``proxy*`` value is proxy-derived; anything else (``not_run``,
#: ``real_required_failed``) is neither and is labelled as such.
REAL_EVALUATION_SOURCE = "real_backtest_engine_adapter"


def find_repo_root() -> Path:
    """Walk up from this file to the directory that contains ``Live/app.py``."""
    here = Path(__file__).resolve()
    for parent in [here, *here.parents]:
        if (parent / "Live" / "app.py").exists():
            return parent
        if parent.name.lower() == "live" and (parent / "app.py").exists():
            return parent.parent
    return here.parent.parent


def default_backend() -> str:
    """Backend preselected in the dropdown, from ``ALGOTRADER_DB_BACKEND``."""
    backend = os.environ.get("ALGOTRADER_DB_BACKEND", "sqlite").strip().lower()
    return backend if backend in {"sqlite", "postgres"} else "sqlite"


def format_cell(value: Any) -> str:
    """Render one table cell: floats to 4dp, long text truncated."""
    if value is None:
        return ""
    if isinstance(value, float):
        return f"{value:.4f}"
    text = str(value)
    return text if len(text) <= 140 else text[:137] + "..."


def is_proxy_evaluation_source(value: Any) -> bool:
    """True for every proxy-derived provenance value (``proxy``, ``proxy_fallback`` ...)."""
    return str(value or "").strip().lower().startswith("proxy")


def render_evaluation_source(value: Any) -> Any:
    """Badge for one ``evaluation_source`` value.

    Proxy-derived rows get a loud ``PROXY`` badge, real-engine rows a ``REAL``
    one, and anything else (``not_run``, failures) a neutral one, so the three
    can never look alike. An empty value renders as an empty cell.
    """
    text = str(value or "").strip()
    if not text:
        return ""
    if is_proxy_evaluation_source(text):
        label, kind = "PROXY", "proxy"
    elif text == REAL_EVALUATION_SOURCE:
        label, kind = "REAL", "real"
    else:
        label, kind = "NOT EVALUATED", "other"
    return html.Span(
        f"{label} · {text}",
        title=text,
        className=f"quant-native-eval-badge quant-native-eval-{kind}",
    )


def coerce_payload(payload: Any) -> dict:
    """Normalise a dashboard payload to a plain dict.

    Accepts the dataclass ``queries.load_quant_dashboard`` returns, a dict, or
    anything else - the last case becomes a FAIL payload rather than an
    exception, so a payload-shape change cannot blank the whole tab.
    """
    if hasattr(payload, "to_dict"):
        return payload.to_dict()
    if isinstance(payload, dict):
        return payload
    return {
        "status": "FAIL",
        "backend": "",
        "repo_root": "",
        "counts": {},
        "sections": {},
        "errors": [f"Unsupported payload type: {type(payload).__name__}"],
        "message": "Experiments payload could not be rendered.",
    }


def render_status(payload_data: Mapping[str, Any]) -> Any:
    """Status card: PASS/WARN/FAIL pill, backend, message, repo, errors."""
    status = str(payload_data.get("status", "UNKNOWN"))
    class_name = (
        "quant-native-status-pass" if status == "PASS"
        else "quant-native-status-warn" if status == "WARN"
        else "quant-native-status-fail"
    )
    children: list[Any] = [
        html.Div(f"Status: {status}", className=class_name),
        html.Div(f"Backend: {payload_data.get('backend', '')}"),
        html.Div(str(payload_data.get("message", ""))),
        html.Div(f"Repo: {payload_data.get('repo_root', '')}", className="quant-native-muted"),
    ]
    errors = payload_data.get("errors") or []
    if errors:
        children.append(
            html.Details(
                children=[
                    html.Summary("Warnings / errors"),
                    html.Pre("\n".join(str(item) for item in errors[:15])),
                ]
            )
        )
    return html.Div(children=children, className="quant-native-card")


def render_counts(counts: Mapping[str, Any] | None) -> Any:
    """Tile grid of quant_schema row counts."""
    counts = counts or {}
    if not counts:
        return html.Div("No experiment table counts available yet.", className="quant-native-muted")
    tiles = []
    for table, value in counts.items():
        # bd ReEquity-e9s.1: -1 means the table does not exist, which is a
        # different statement from "0 rows". Rendering the raw sentinel
        # would just move the confusion rather than remove it.
        try:
            missing = int(value) < 0
        except (TypeError, ValueError):
            missing = False
        display = "not created" if missing else str(value)
        value_class = "quant-native-count-value"
        if missing:
            value_class += " quant-native-count-missing"
        tiles.append(
            html.Div(
                className="quant-native-count-tile",
                children=[
                    html.Div(str(table).replace("_", " ").title(), className="quant-native-count-label"),
                    html.Div(display, className=value_class),
                ],
            )
        )
    return html.Div(className="quant-native-count-grid", children=tiles)


def render_section_table(section_key: str, rows: Sequence[Mapping[str, Any]] | None) -> Any:
    """One titled table per payload section, or a 'No rows yet.' card."""
    rows = list(rows or [])
    title = SECTION_TITLES.get(section_key, str(section_key).replace("_", " ").title())
    if not rows:
        return html.Div(
            className="quant-native-card",
            children=[
                html.H3(title),
                html.Div("No rows yet.", className="quant-native-muted"),
            ],
        )
    preferred = [
        col for col in [EVALUATION_SOURCE_COLUMN, *SECTION_PREFERRED_COLUMNS.get(section_key, [])]
        if any(col in row for row in rows)
    ]
    extras: list[str] = []
    for row in rows:
        for col in row.keys():
            if col not in preferred and col not in extras:
                extras.append(col)
    columns = (preferred + extras)[:MAX_SECTION_COLUMNS]
    return html.Div(
        className="quant-native-card quant-native-table-card",
        children=[
            html.H3(title),
            html.Table([
                html.Thead(html.Tr([html.Th(col) for col in columns])),
                html.Tbody([
                    html.Tr(
                        [
                            html.Td(
                                render_evaluation_source(row.get(col))
                                if col == EVALUATION_SOURCE_COLUMN
                                else format_cell(row.get(col))
                            )
                            for col in columns
                        ],
                        className=(
                            "quant-native-row-proxy"
                            if is_proxy_evaluation_source(row.get(EVALUATION_SOURCE_COLUMN))
                            else None
                        ),
                    )
                    for row in rows
                ]),
            ]),
        ],
    )


def build_quant_dashboard_layout(extra_panels: Iterable[Any] = ()) -> Any:
    """Build the Quant Dashboard page body.

    ``extra_panels`` are placed after the controls card and before the status
    panel. ``Live/app.py`` passes the Research Loop controls panel there.

    That argument exists to replace DOM hunting. The previous ``_v24_9_1_``
    block in ``app.py`` located this page by searching the whole layout for a
    component whose className contained ``quant-native-page``, then spliced
    itself into ``children`` at hardcoded index 2 - and when the search missed
    it only printed a line while still reporting the subsystem as registered
    (bd ReEquity-0e6). Composition is now explicit and checked by the import.

    The ``quant-native-page`` class is kept because the stylesheet keys off it.
    It is no longer an injection anchor.
    """
    return html.Div(
        className="quant-native-page",
        children=[
            html.Div(
                className="quant-native-header",
                children=[
                    html.Div([
                        html.H2("Experiments"),
                        html.Div(
                            "Native read-only dashboard. One main app, no second terminal. Research/simulation only.",
                            className="quant-native-muted",
                        ),
                    ]),
                    html.Div("No broker calls. No live orders.", className="quant-native-safety-pill"),
                ],
            ),
            html.Div(
                className="quant-native-card quant-native-controls",
                children=[
                    html.Label("Rows"),
                    dcc.Dropdown(
                        id="quant-dashboard-row-limit",
                        options=[
                            {"label": "5 rows", "value": 5},
                            {"label": "10 rows", "value": 10},
                            {"label": "25 rows", "value": 25},
                            {"label": "50 rows", "value": 50},
                            {"label": "100 rows", "value": 100},
                            {"label": "150 rows", "value": 150},
                            {"label": "200 rows", "value": 200},
                            {"label": "Max", "value": 9999},
                        ],
                        value=5,
                        searchable=False,
                        clearable=False,
                        className="dropdownInteriorValueBlack",
                    ),
                    html.Label("Backend"),
                    dcc.Dropdown(
                        id="quant-dashboard-native-backend",
                        value=default_backend(),
                        searchable=False,
                        clearable=False,
                        options=[
                            {"label": "SQLite fallback", "value": "sqlite"},
                            {"label": "PostgreSQL", "value": "postgres"},
                        ],
                        className="dropdownInteriorValueBlack",
                    ),
                    html.Button("Refresh", id="quant-dashboard-native-refresh", n_clicks=0),
                    dcc.Store(id="quant-dashboard-native-repo-root", data=str(find_repo_root())),
                ],
            ),
            *list(extra_panels),
            html.Div(id="quant-dashboard-native-status"),
            html.Div(id="quant-dashboard-native-counts"),
            html.Div(id="quant-dashboard-native-sections", className="quant-native-sections"),
        ],
    )
