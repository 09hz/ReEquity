from __future__ import annotations

from dash import Input, Output, State, dcc, html, no_update

from .data_library_queries import get_artifact_preview, load_catalog_view
from .postgres_status_callbacks import register_postgres_status_callbacks
from .scan_job_manager import (
    CatalogScanRequest,
    get_catalog_scan_job_manager,
    snapshot_to_store,
)


def _scan_progress_children(state: dict):
    """Render one scan job's progress.

    html.Progress is a plain <progress> element, so the bar needs no CSS and
    cannot drift out of sync with style.workstation.css.
    """
    status = str(state.get("status") or "idle")
    percent = float(state.get("percent") or 0.0)
    message = str(state.get("message") or "")
    error = str(state.get("error") or "")

    line = f"Scan {status} · {percent:.0f}%"
    if message:
        line = f"{line} · {message}"
    children = [
        html.Div(line, className="data-library-muted"),
        html.Progress(value=str(int(percent)), max="100"),
    ]
    if error:
        children.append(html.Div(error, className="data-library-muted"))
    return children


def register_data_library_callbacks(app) -> None:
    """Register callbacks for Data Library UI.

    Research/simulation only. These callbacks read/index artifacts but never move/delete files.
    """
    if getattr(app, "_data_library_callbacks_registered", False):
        return
    setattr(app, "_data_library_callbacks_registered", True)

    @app.callback(
        Output("data-library-status", "children"),
        Output("data-library-artifacts-store", "data"),
        Output("data-library-artifact-select", "options"),
        Output("data-library-artifact-select", "value"),
        Output("data-library-artifact-type-filter", "options"),
        Output("data-library-extension-filter", "options"),
        Output("data-library-results-table", "children"),
        Input("data-library-refresh-btn", "n_clicks"),
        Input("data-library-catalog-refresh-trigger", "data"),
        Input("data-library-artifact-type-filter", "value"),
        Input("data-library-extension-filter", "value"),
        Input("data-library-search-input", "value"),
        Input("data-library-limit-input", "value"),
        State("main-tabs", "value"),
        prevent_initial_call=False,
    )
    def _refresh_data_library(refresh_clicks, _scan_finished, artifact_type, extension, search, limit, _main_tab):
        # This callback no longer scans. The Rescan button starts a background
        # job (below) and bumps data-library-catalog-refresh-trigger when it
        # finishes, which is the Input that brings us back here. The old
        # synchronous `do_scan=True` path is GONE, not bypassed
        # (bd ReEquity-5ut.7, AGENTS.md rule 4).
        try:
            result = load_catalog_view(
                artifact_type=artifact_type or "",
                extension=extension or "",
                search=search or "",
                limit=int(limit or 100),
            )
            artifacts = result.get("artifacts", [])
            counts = result.get("counts", {})

            status = (
                f"Catalog loaded. Showing {len(artifacts)} artifacts. "
                f"Catalog artifacts={counts.get('data_artifacts', 0)}. "
                "No files moved or deleted."
            )

            table_markdown = result.get("table_markdown", "No artifacts found.")
            table_component = dcc.Markdown(table_markdown, className="data-library-table-markdown")

            selected = artifacts[0].get("artifact_id") if artifacts else None
            filters = result.get("filter_options", {})
            return (
                status,
                artifacts,
                result.get("artifact_options", []),
                selected,
                filters.get("artifact_types", []),
                filters.get("extensions", []),
                table_component,
            )
        except Exception as exc:
            return (
                f"Data Library refresh failed: {exc}",
                no_update,
                no_update,
                no_update,
                no_update,
                no_update,
                no_update,
            )

    @app.callback(
        Output("data-library-scan-job-store", "data"),
        Output("data-library-scan-progress", "children"),
        Output("data-library-scan-poll", "disabled"),
        Output("data-library-scan-cancel-btn", "disabled"),
        Input("data-library-scan-btn", "n_clicks"),
        prevent_initial_call=True,
    )
    def _start_catalog_scan(_clicks):
        """Start a background scan and return at once.

        The walk of Live/data used to happen inside the refresh callback, so a
        large tree blocked the Dash worker with no progress and no way out.
        """
        from .data_library_queries import find_live_root

        manager = get_catalog_scan_job_manager()
        try:
            active = manager.active_jobs()
            if active:
                state = snapshot_to_store(active[0])
                return state, _scan_progress_children(state), False, False

            snapshot = manager.start_scan(
                CatalogScanRequest(live_root=str(find_live_root()))
            )
            state = snapshot_to_store(snapshot)
            print(f"[DATA LIBRARY SCAN JOB STARTED] job_id={snapshot.job_id}", flush=True)
            return state, _scan_progress_children(state), False, False
        except Exception as exc:
            print(f"[DATA LIBRARY SCAN JOB START ERROR] {exc}", flush=True)
            return (
                {},
                [html.Div(f"Could not start the catalog scan: {exc}")],
                True,
                True,
            )

    @app.callback(
        Output("data-library-scan-job-store", "data", allow_duplicate=True),
        Output("data-library-scan-progress", "children", allow_duplicate=True),
        Output("data-library-scan-poll", "disabled", allow_duplicate=True),
        Output("data-library-scan-cancel-btn", "disabled", allow_duplicate=True),
        Output("data-library-catalog-refresh-trigger", "data"),
        Input("data-library-scan-poll", "n_intervals"),
        Input("data-library-scan-cancel-btn", "n_clicks"),
        State("data-library-scan-job-store", "data"),
        State("data-library-catalog-refresh-trigger", "data"),
        prevent_initial_call=True,
    )
    def _poll_catalog_scan(_intervals, _cancel_clicks, job_store, refresh_trigger):
        """Poll one scan job; stop the Interval and reload the table when done.

        Cancellation and the job's timeout both land here: the manager reports
        a terminal status, the Interval is disabled, and the trigger is bumped
        so the table reflects whatever the scan did manage to index.
        """
        from dash import callback_context

        job_id = str((job_store or {}).get("job_id") or "").strip()

        # The poll Interval starts ENABLED, so its first tick after the tab
        # mounts doubles as reconciliation: a tab reopened while a scan is
        # still running adopts it instead of leaving it orphaned with its slot
        # held (bd ReEquity-guc). With nothing held and nothing running it
        # disables itself below.
        manager = get_catalog_scan_job_manager()
        try:
            triggered = (
                callback_context.triggered[0]["prop_id"].split(".")[0]
                if callback_context.triggered
                else ""
            )
            if triggered == "data-library-scan-cancel-btn" and job_id:
                snapshot = manager.cancel(job_id)
            else:
                snapshot = manager.job_to_follow(job_id)
            if snapshot is None and not job_id:
                return no_update, no_update, True, True, no_update
        except Exception as exc:
            return (
                {},
                [html.Div(f"Catalog scan job error: {exc}")],
                True,
                True,
                no_update,
            )

        if snapshot is None:
            return (
                {},
                [html.Div("The catalog scan job was not found.")],
                True,
                True,
                no_update,
            )

        state = snapshot_to_store(snapshot)
        children = _scan_progress_children(state)
        if not snapshot.done:
            return state, children, False, False, no_update

        print(
            f"[DATA LIBRARY SCAN JOB {snapshot.status.upper()}] "
            f"job_id={snapshot.job_id} message={snapshot.message}",
            flush=True,
        )
        return state, children, True, True, int(refresh_trigger or 0) + 1

    @app.callback(
        Output("data-library-preview", "children"),
        Input("data-library-artifact-select", "value"),
        State("data-library-artifacts-store", "data"),
        State("main-tabs", "value"),
        prevent_initial_call=False,
    )
    def _preview_artifact(artifact_id, artifacts, _main_tab):
        if not artifact_id:
            return (
                "Select an artifact to preview Markdown, JSON, or CSV catalog data.\n\n"
                "Use **Rescan Live/data** after generating new artifacts."
            )

        try:
            return get_artifact_preview(artifact_id=str(artifact_id))
        except Exception as exc:
            return f"Preview failed:\n\n```text\n{exc}\n```"

    # Registered here, inside the sentinel guard above, so it cannot run twice.
    register_postgres_status_callbacks(app)


# The v24.1 PostgreSQL Status Callback integration block was DELETED here
# (bd ReEquity-68o.3). It rebound register_data_library_callbacks to a wrapper
# that called the original and then registered the Postgres callbacks - one of
# four stacked wrappers around one panel, and a module-level rebinding of a
# public name, so an importer could not tell which function it was calling.
#
# Checked and NOT a bug, recorded so the next reader does not re-derive it:
# the wrapper called the Postgres registration unconditionally, past the
# original's early return, but register_postgres_status_callbacks carries its
# own sentinel (postgres_status_callbacks.py:120, set at :208), so a second
# call was already a no-op. Verified by calling it twice against the old code:
# 3 callbacks both times, no DuplicateCallback. The call now sits inside this
# function's guard, which makes that safety local and visible instead of
# depending on a sentinel two modules away.
#
# The try/except was not protecting an optional dependency: psycopg is imported
# lazily inside the service functions, so this import cannot fail on a
# SQLite-only install. It only converted a real error into a printed line while
# leaving the Data Library callbacks registered and the Postgres panel inert -
# a dead panel in a healthy-looking app. Failures now surface through
# STARTUP_HEALTH.guard in app.py.
