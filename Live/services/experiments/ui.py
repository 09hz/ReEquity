"""The Experiments tab: layout and renderers (bd ReEquity-3d0.6).

ONE tab for research output, replacing the separate Data Library and
Experiments tabs, which were two views of the same thing: runs are the index,
artifacts are the files runs wrote. Three views:

* **Runs** - the master list over the typed quant schema (experiment,
  strategy, backtest, walk-forward and universe rows; Auto Lab Theme runs
  carry ``module=auto_lab_theme``), filtered by kind, symbol, strategy, status
  and date;
* **Run detail** - beside it, the selected run's fields, its data-quality
  events and ITS artifacts, previewed by the Data Library's existing
  Markdown / JSON / CSV renderers (``data_library_queries.get_artifact_preview``,
  imported, not copied);
* **All artifacts** - the former Data Library: the whole catalog with its
  filters, for orphans and files written outside any run, plus the catalog
  scan controls. Its component ids keep their ``data-library-*`` names: it is
  the same component, moved.

The counts / health panel heads the tab. The PostgreSQL status panels the
owner asked to drop were already deleted with PostgreSQL itself (bd
ReEquity-vn8); the "Backend: sqlite" line that reports where data lives is
kept (bd ReEquity-r8i).

Declared, never injected: ``Live/app.py`` places ``build_experiments_layout()``
in its dcc.Tabs and calls ``register_experiments_callbacks(app)`` (in
``callbacks.py``) like every other subsystem. Read-only apart from the catalog
scan job (bd ReEquity-8ez: no broker calls, no orders).
"""

from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Mapping, Sequence

from dash import dcc, html

from services.experiments.queries import RUN_KINDS, find_repo_root

__all__ = [
    "REAL_EVALUATION_SOURCE",
    "build_all_artifacts_view",
    "build_experiments_layout",
    "coerce_payload",
    "format_cell",
    "format_timestamp",
    "is_proxy_evaluation_source",
    "render_counts",
    "render_evaluation_source",
    "render_run_detail",
    "render_run_table",
    "render_status",
    "run_select_options",
    "tile_counts",
]

#: The only value that means "the real engine produced this number". Every
#: ``proxy*`` value is proxy-derived; anything else (``not_backtested``,
#: ``not_run``) is neither and is labelled as such.
REAL_EVALUATION_SOURCE = "real_backtest_engine_adapter"

ROW_LIMIT_OPTIONS = [{"label": f"{n} rows", "value": n} for n in (10, 25, 50, 100, 200, 500)] + [
    {"label": "Max", "value": 1000}
]

KIND_OPTIONS = [{"label": "All run kinds", "value": ""}] + [
    {"label": spec.label, "value": kind} for kind, spec in RUN_KINDS.items()
]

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

RUN_FILTER_OPTIONS = [
    {"label": "All files", "value": ""},
    {"label": "Not tied to a run", "value": "unattached"},
    {"label": "Tied to a run", "value": "attached"},
]

RUN_TABLE_COLUMNS: Sequence[tuple[str, str]] = (
    ("created_at", "Created"),
    ("kind_label", "Kind"),
    ("run_id", "Run"),
    ("symbol", "Symbol"),
    ("strategy", "Strategy"),
    ("status", "Status"),
    # After Status, not first: most runs never record provenance, and a
    # blank leading column pushed the identifying columns off-screen
    # (bd ReEquity-3x0, audit H2).
    ("evaluation_source", "Evaluation"),
    ("module", "Module"),
    ("summary", "Summary"),
)

# Short, fixed-shape values that read badly when broken across lines
# ("capture/d"). The other columns (ids, strategy keys, summaries) wrap, so
# the table fits its card instead of scrolling sideways (bd ReEquity-3d0.9).
RUN_TABLE_FIXED_COLUMNS = frozenset({"created_at", "kind_label", "status", "module"})

NO_RUN_SELECTED = "Select a run to see its fields and the artifacts it produced."
NO_ARTIFACT_SELECTED = "Select an artifact to preview Markdown, JSON, or CSV catalog data."


# ---------------------------------------------------------------------------
# Cell and badge renderers
# ---------------------------------------------------------------------------


def format_cell(value: Any) -> str:
    """Render one table cell: floats to 4dp, long text truncated."""
    if value is None:
        return ""
    if isinstance(value, float):
        return f"{value:.4f}"
    text = str(value)
    return text if len(text) <= 140 else text[:137] + "..."


def format_timestamp(value: Any) -> str:
    """``2026-11-28T22:05:38.626932+00:00`` -> ``2026-11-28 22:05 UTC``.

    Offset-aware values are shown in UTC; a naive one is shown as written,
    minus seconds, without claiming a zone. Anything unparseable (a bare
    date included) is returned unchanged. Display only: rows are still
    ordered by the raw ``created_at`` string in ``queries.list_runs``.
    """
    text = str(value or "").strip()
    if "T" not in text and " " not in text:
        return text
    try:
        moment = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        return text
    if moment.tzinfo is None:
        return moment.strftime("%Y-%m-%d %H:%M")
    return moment.astimezone(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")


def _run_cell(key: str, run: Mapping[str, Any]) -> Any:
    value = run.get(key)
    if key == "evaluation_source":
        return render_evaluation_source(value)
    if key == "created_at":
        return format_timestamp(value)
    return format_cell(value)


def is_proxy_evaluation_source(value: Any) -> bool:
    """True for every proxy-derived provenance value (``proxy``, ``proxy_fallback`` ...)."""
    return str(value or "").strip().lower().startswith("proxy")


def render_evaluation_source(value: Any) -> Any:
    """Badge for one ``evaluation_source`` value (bd ReEquity-7ti.4).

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
        className=f"experiments-eval-badge experiments-eval-{kind}",
    )


def coerce_payload(payload: Any) -> dict:
    """Normalise a refresh payload to a plain dict.

    Accepts the dataclass ``queries.load_experiments`` returns, a dict, or
    anything else - the last becomes a FAIL payload rather than an exception,
    so a payload-shape change cannot blank the whole tab.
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
        "catalog_counts": {},
        "runs": [],
        "status_options": [],
        "errors": [f"Unsupported payload type: {type(payload).__name__}"],
        "message": "Experiments payload could not be rendered.",
    }


# ---------------------------------------------------------------------------
# Counts / health panel
# ---------------------------------------------------------------------------


def render_status(payload_data: Mapping[str, Any]) -> Any:
    """Status card: PASS/WARN/FAIL pill, storage backend, message, repo, errors."""
    status = str(payload_data.get("status", "UNKNOWN"))
    class_name = (
        "experiments-status-pass"
        if status == "PASS"
        else "experiments-status-warn"
        if status == "WARN"
        else "experiments-status-fail"
    )
    children: list[Any] = [
        html.Div(f"Status: {status}", className=class_name),
        html.Div(f"Backend: {payload_data.get('backend', '')}"),
        html.Div(str(payload_data.get("message", ""))),
        html.Div(f"Repo: {payload_data.get('repo_root', '')}", className="experiments-muted"),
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
    return html.Div(children=children, className="experiments-card")


def tile_counts(payload_data: Mapping[str, Any]) -> dict[str, Any]:
    """The values behind the count tiles, in display order.

    Quant table row counts, then catalog counts - except the Symbols tile,
    which shows the distinct symbols the runs reference
    (``queries.count_run_symbols``), not the ``symbols`` table's rows: that
    table is not filled by the run path, so it read 0 beside runs on AMD,
    NVDA and others (bd ReEquity-3x0).
    """
    counts = {**(payload_data.get("counts") or {}), **(payload_data.get("catalog_counts") or {})}
    if "symbols" in counts and "run_symbol_count" in payload_data:
        counts["symbols"] = payload_data["run_symbol_count"]
    return counts


def render_counts(counts: Mapping[str, Any] | None) -> Any:
    """Tile grid of row counts; ``-1`` reads "not created", not 0 (bd ReEquity-e9s.1)."""
    counts = counts or {}
    if not counts:
        return html.Div("No experiment table counts available yet.", className="experiments-muted")
    tiles = []
    for table, value in counts.items():
        try:
            missing = int(value) < 0
        except (TypeError, ValueError):
            missing = False
        display = "not created" if missing else str(value)
        value_class = "experiments-count-value"
        if missing:
            value_class += " experiments-count-missing"
        tiles.append(
            html.Div(
                className="experiments-count-tile",
                children=[
                    html.Div(
                        str(table).replace("_", " ").title(), className="experiments-count-label"
                    ),
                    html.Div(display, className=value_class),
                ],
            )
        )
    return html.Div(className="experiments-count-grid", children=tiles)


# ---------------------------------------------------------------------------
# Runs master list and detail pane
# ---------------------------------------------------------------------------


def run_select_options(runs: Sequence[Mapping[str, Any]]) -> list[dict[str, str]]:
    """Dropdown options for the master list; rows without an id cannot be opened."""
    options = []
    for run in runs:
        if not run.get("key"):
            continue
        label = " | ".join(
            str(part)
            for part in (
                run.get("kind_label"),
                run.get("run_id"),
                run.get("symbol"),
                run.get("strategy"),
                run.get("status"),
            )
            if part
        )
        options.append({"label": label[:180], "value": str(run["key"])})
    return options


def render_run_table(runs: Sequence[Mapping[str, Any]] | None) -> Any:
    """The master list. Proxy-scored rows are badged and edge-marked."""
    runs = list(runs or [])
    if not runs:
        return html.Div("No runs match these filters.", className="experiments-muted")
    columns = [
        (key, title)
        for key, title in RUN_TABLE_COLUMNS
        # Provenance is shown only when some row carries it, so tables of
        # runs that never record it do not grow an empty column.
        if key != "evaluation_source" or any(run.get(key) for run in runs)
    ]
    return html.Div(
        className="experiments-table-card experiments-run-table",
        children=html.Table(
            className="experiments-table",
            children=[
                html.Thead(html.Tr([html.Th(title) for _, title in columns])),
                html.Tbody(
                    [
                        html.Tr(
                            [
                                html.Td(
                                    _run_cell(key, run),
                                    title=str(run.get(key) or "") if key == "created_at" else None,
                                    className=(
                                        "experiments-cell-fixed"
                                        if key in RUN_TABLE_FIXED_COLUMNS
                                        else None
                                    ),
                                )
                                for key, _ in columns
                            ],
                            className=(
                                "experiments-row-proxy"
                                if is_proxy_evaluation_source(run.get("evaluation_source"))
                                else None
                            ),
                        )
                        for run in runs
                    ]
                ),
            ],
        ),
    )


def _field_table(fields: Mapping[str, Any]) -> Any:
    rows = []
    for key, value in fields.items():
        if value in (None, ""):
            continue
        cell = render_evaluation_source(value) if key == "evaluation_source" else format_cell(value)
        rows.append(html.Tr([html.Th(str(key)), html.Td(cell)]))
    return html.Table(
        className="experiments-table experiments-field-table", children=html.Tbody(rows)
    )


def render_run_detail(detail: Mapping[str, Any] | None) -> Any:
    """The selected run's fields, its experiment and its data-quality events."""
    detail = detail or {}
    if not detail.get("found"):
        errors = detail.get("errors") or []
        return html.Div(
            [html.Div(NO_RUN_SELECTED, className="experiments-muted")]
            + [html.Div(str(item), className="experiments-muted") for item in errors[:5]]
        )
    kind = RUN_KINDS.get(str(detail.get("kind")))
    artifacts = detail.get("artifacts") or []
    children: list[Any] = [
        html.H4(f"{kind.label if kind else 'Run'} {detail.get('row_id')}"),
        html.Div(
            f"Run (experiment): {detail.get('experiment_id') or 'none recorded'} · "
            f"{len(artifacts)} artifact(s) attached",
            className="experiments-muted",
        ),
        _field_table(detail.get("row") or {}),
    ]
    experiment = detail.get("experiment") or {}
    if experiment and detail.get("kind") != "experiment":
        children.append(
            html.Details(
                [
                    html.Summary(f"Experiment {experiment.get('experiment_id', '')}"),
                    _field_table(experiment),
                ]
            )
        )
    events = detail.get("quality_events") or []
    if events:
        children.append(
            html.Details(
                [
                    html.Summary(f"Data-quality events ({len(events)})"),
                    html.Ul(
                        [
                            html.Li(
                                f"[{event.get('severity', '')}] {event.get('event_type', '')}: "
                                f"{format_cell(event.get('message'))}"
                            )
                            for event in events
                        ]
                    ),
                ]
            )
        )
    if not artifacts:
        children.append(
            html.Div(
                "No catalogued artifact is attached to this run. If the run is new, "
                "use Rescan Live/data under All artifacts.",
                className="experiments-muted",
            )
        )
    return html.Div(children)


# ---------------------------------------------------------------------------
# Layout
# ---------------------------------------------------------------------------


def _field(label: str, control: Any, *, small: bool = False) -> Any:
    return html.Div(
        className="data-library-field data-library-small-field" if small else "data-library-field",
        children=[html.Label(label, className="surfaceTextWhite"), control],
    )


def build_runs_view() -> Any:
    """Master list (left) and run detail with artifact previews (right)."""
    return html.Div(
        className="experiments-runs-view",
        children=[
            html.Div(
                className="data-library-toolbar experiments-run-filters",
                children=[
                    _field(
                        "Kind",
                        dcc.Dropdown(
                            id="experiments-kind-filter",
                            options=KIND_OPTIONS,
                            value="",
                            clearable=False,
                            className="data-library-dropdown",
                        ),
                    ),
                    _field(
                        "Symbol",
                        dcc.Input(
                            id="experiments-symbol-filter",
                            type="text",
                            placeholder="AMD",
                            debounce=True,
                            className="data-library-input field-num",
                        ),
                        small=True,
                    ),
                    _field(
                        "Strategy",
                        dcc.Input(
                            id="experiments-strategy-filter",
                            type="text",
                            placeholder="strategy, family, theme...",
                            debounce=True,
                            className="data-library-input field-md",
                        ),
                    ),
                    _field(
                        "Status",
                        dcc.Dropdown(
                            id="experiments-status-filter",
                            options=[],
                            value=None,
                            placeholder="Any status",
                            className="data-library-dropdown field-sm",
                        ),
                        small=True,
                    ),
                    _field(
                        "Date",
                        dcc.DatePickerRange(
                            id="experiments-date-filter",
                            display_format="YYYY-MM-DD",
                            clearable=True,
                        ),
                    ),
                    _field(
                        "Rows",
                        dcc.Dropdown(
                            id="experiments-row-limit",
                            options=ROW_LIMIT_OPTIONS,
                            value=100,
                            searchable=False,
                            clearable=False,
                            className="data-library-dropdown field-sm",
                        ),
                        small=True,
                    ),
                    html.Button(
                        "Refresh",
                        id="experiments-refresh",
                        n_clicks=0,
                        className="data-library-button",
                    ),
                ],
            ),
            html.Div(
                className="data-library-main",
                children=[
                    html.Div(
                        className="data-library-left",
                        children=[
                            html.H3("Runs", className="surfaceTextWhite"),
                            dcc.Dropdown(
                                id="experiments-run-select",
                                options=[],
                                value=None,
                                placeholder="Select a run...",
                                className="data-library-dropdown field-lg",
                            ),
                            html.Div(id="experiments-run-table", className="data-library-results"),
                        ],
                    ),
                    html.Div(
                        className="data-library-right",
                        children=[
                            html.H3("Run detail", className="surfaceTextWhite"),
                            html.Div(id="experiments-run-detail", children=NO_RUN_SELECTED),
                            html.H4("Artifacts of this run", className="surfaceTextWhite"),
                            dcc.Dropdown(
                                id="experiments-run-artifact-select",
                                options=[],
                                value=None,
                                placeholder="Select one of this run's artifacts...",
                                className="data-library-dropdown field-lg",
                            ),
                            html.Div(
                                id="experiments-run-artifacts", className="data-library-results"
                            ),
                            dcc.Markdown(
                                id="experiments-run-artifact-preview",
                                className="data-library-preview",
                                children=NO_ARTIFACT_SELECTED,
                            ),
                        ],
                    ),
                ],
            ),
        ],
    )


def build_all_artifacts_view() -> Any:
    """The whole Data Catalog with the former Data Library's filters and scan."""
    return html.Div(
        className="data-library-root",
        children=[
            # The Rescan button starts a background job instead of scanning on
            # the callback thread (bd ReEquity-5ut.7). These three carry it:
            # the job id and its last snapshot, the poll that drives progress,
            # and a trigger the poll bumps once so the artifact lists reload
            # exactly when the scan finishes.
            dcc.Store(id="data-library-scan-job-store", storage_type="memory"),
            dcc.Store(id="data-library-catalog-refresh-trigger", storage_type="memory"),
            # Starts enabled on purpose (bd ReEquity-guc): the first tick asks
            # the scan manager whether a scan is already running - one started
            # before this tab was reloaded - and reattaches to it. With nothing
            # running the poll disables itself on that tick.
            dcc.Interval(id="data-library-scan-poll", interval=1000, disabled=False),
            html.P(
                "Every Markdown, JSON and CSV file indexed by the Data Catalog, including "
                "files not tied to any run.",
                className="data-library-muted",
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
                    _field(
                        "Artifact type",
                        dcc.Dropdown(
                            id="data-library-artifact-type-filter",
                            options=ARTIFACT_TYPE_OPTIONS,
                            value="",
                            clearable=False,
                            className="data-library-dropdown",
                        ),
                    ),
                    _field(
                        "Extension",
                        dcc.Dropdown(
                            id="data-library-extension-filter",
                            options=EXTENSION_OPTIONS,
                            value="",
                            clearable=False,
                            className="data-library-dropdown field-sm",
                        ),
                        small=True,
                    ),
                    _field(
                        "Run",
                        dcc.Dropdown(
                            id="data-library-run-filter",
                            options=RUN_FILTER_OPTIONS,
                            value="",
                            clearable=False,
                            className="data-library-dropdown field-sm",
                        ),
                        small=True,
                    ),
                    _field(
                        "Search",
                        dcc.Input(
                            id="data-library-search-input",
                            type="text",
                            placeholder="symbol, theme, filename, path, tag...",
                            debounce=True,
                            className="data-library-input field-md",
                        ),
                    ),
                    _field(
                        "Limit",
                        dcc.Input(
                            id="data-library-limit-input",
                            type="number",
                            value=100,
                            min=10,
                            max=500,
                            step=10,
                            debounce=True,
                            className="data-library-input field-num",
                        ),
                        small=True,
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
                                className="data-library-dropdown field-lg",
                            ),
                            html.Div(
                                id="data-library-results-table", className="data-library-results"
                            ),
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
                                    f"{NO_ARTIFACT_SELECTED}\n\n"
                                    "Use **Rescan Live/data** after generating new backtests, packets, or reports."
                                ),
                            ),
                        ],
                    ),
                ],
            ),
        ],
    )


def build_experiments_layout() -> Any:
    """The Experiments tab body. Builds without a database and writes nothing."""
    return html.Div(
        className="experiments-page",
        children=[
            html.Div(
                className="experiments-header",
                children=[
                    html.Div(
                        [
                            html.H2("Experiments"),
                            html.Div(
                                "Research runs and the files they produced. Read-only; "
                                "research/simulation only.",
                                className="experiments-muted",
                            ),
                        ]
                    ),
                    html.Div(
                        "No broker calls. No live orders.", className="experiments-safety-pill"
                    ),
                ],
            ),
            dcc.Store(id="experiments-repo-root", data=str(find_repo_root(Path(__file__)))),
            html.Div(
                className="experiments-health",
                children=[html.Div(id="experiments-counts")],
            ),
            dcc.Tabs(
                id="experiments-views",
                value="runs",
                className="experiments-views",
                children=[
                    dcc.Tab(
                        label="Runs",
                        value="runs",
                        className="experiments-view-tab",
                        selected_className="experiments-view-tab-selected",
                        children=[build_runs_view()],
                    ),
                    dcc.Tab(
                        label="All artifacts",
                        value="artifacts",
                        className="experiments-view-tab",
                        selected_className="experiments-view-tab-selected",
                        children=[build_all_artifacts_view()],
                    ),
                ],
            ),
            # Store diagnostics (status, backend, repo path) are for checking the
            # install, not for reading results: they sat first on the page, above
            # the runs (bd ReEquity-fmx, audit L7). Same panel, after the content.
            html.Div(
                className="experiments-health experiments-diagnostics",
                children=[html.Div(id="experiments-status")],
            ),
        ],
    )
