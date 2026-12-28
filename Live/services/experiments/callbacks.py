"""Callbacks of the Experiments tab (bd ReEquity-3d0.6).

Three groups, all read-only except the catalog scan job:

* the master list and the counts / health panel (``refresh_experiments``);
* the detail pane - the selected run's fields and artifacts
  (``show_run_detail``) and the preview of one of them
  (``preview_run_artifact``);
* All artifacts - the former Data Library's catalog browser, its preview and
  its background scan job, moved here from
  ``services/data_catalog/data_library_callbacks.py`` with their behaviour
  unchanged (bd ReEquity-5ut.7, bd ReEquity-guc).

Previews of both views go through ONE renderer,
``data_library_queries.get_artifact_preview``.
"""

from __future__ import annotations

from pathlib import Path

from dash import Input, Output, State, callback_context, dcc, html, no_update

from services.data_catalog.data_library_queries import (
    artifact_dropdown_options,
    find_live_root,
    format_artifact_table_markdown,
    get_artifact_preview,
    load_catalog_view,
)
from services.data_catalog.scan_job_manager import (
    CatalogScanRequest,
    get_catalog_scan_job_manager,
    snapshot_to_store,
)
from services.experiments.queries import load_experiments, load_run_detail, parse_run_key
from services.experiments.ui import (
    NO_ARTIFACT_SELECTED,
    coerce_payload,
    render_counts,
    render_run_detail,
    render_run_table,
    render_status,
    run_select_options,
)

__all__ = ["register_experiments_callbacks"]

_REGISTERED_FLAG = "_experiments_callbacks_registered"


def _scan_progress_children(state: dict):
    """One scan job's progress; html.Progress needs no CSS to stay in sync."""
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


def _live_root(repo_root) -> Path | None:
    """The Live root of the checkout the tab shows; None means this app's own."""
    return Path(repo_root) / "Live" if repo_root else None


def _preview(artifact_id, repo_root) -> str:
    if not artifact_id:
        return NO_ARTIFACT_SELECTED
    try:
        return get_artifact_preview(live_root=_live_root(repo_root), artifact_id=str(artifact_id))
    except Exception as exc:
        return f"Preview failed:\n\n```text\n{exc}\n```"


def register_experiments_callbacks(app) -> None:
    """Register the Experiments tab's callbacks, once per app."""
    if getattr(app, _REGISTERED_FLAG, False):
        return
    setattr(app, _REGISTERED_FLAG, True)

    # -- Runs: master list + counts / health ---------------------------------

    @app.callback(
        Output("experiments-status", "children"),
        Output("experiments-counts", "children"),
        Output("experiments-run-table", "children"),
        Output("experiments-run-select", "options"),
        Output("experiments-run-select", "value"),
        Output("experiments-status-filter", "options"),
        Input("experiments-refresh", "n_clicks"),
        Input("experiments-kind-filter", "value"),
        Input("experiments-symbol-filter", "value"),
        Input("experiments-strategy-filter", "value"),
        Input("experiments-status-filter", "value"),
        Input("experiments-date-filter", "start_date"),
        Input("experiments-date-filter", "end_date"),
        Input("experiments-row-limit", "value"),
        Input("data-library-catalog-refresh-trigger", "data"),
        State("experiments-repo-root", "data"),
        State("experiments-run-select", "value"),
        prevent_initial_call=False,
    )
    def refresh_experiments(
        _clicks,
        kind,
        symbol,
        strategy,
        status,
        date_from,
        date_to,
        limit,
        _scan_done,
        repo_root,
        selected,
    ):
        data = coerce_payload(
            load_experiments(
                repo_root=repo_root or None,
                kind=kind or "",
                symbol=symbol or "",
                strategy=strategy or "",
                status=status or "",
                date_from=date_from or "",
                date_to=date_to or "",
                limit=limit or 100,
            )
        )
        runs = data.get("runs") or []
        options = run_select_options(runs)
        values = [option["value"] for option in options]
        keep = selected if selected in values else (values[0] if values else None)
        counts = {**(data.get("counts") or {}), **(data.get("catalog_counts") or {})}
        return (
            render_status(data),
            render_counts(counts),
            render_run_table(runs),
            options,
            keep,
            [{"label": item, "value": item} for item in data.get("status_options") or []],
        )

    # -- Run detail ----------------------------------------------------------

    @app.callback(
        Output("experiments-run-detail", "children"),
        Output("experiments-run-artifact-select", "options"),
        Output("experiments-run-artifact-select", "value"),
        Output("experiments-run-artifacts", "children"),
        Input("experiments-run-select", "value"),
        State("experiments-repo-root", "data"),
        prevent_initial_call=False,
    )
    def show_run_detail(selected, repo_root):
        kind, row_id = parse_run_key(selected)
        if not kind:
            return render_run_detail(None), [], None, None
        detail = load_run_detail(repo_root=repo_root or None, kind=kind, row_id=row_id)
        artifacts = detail.get("artifacts") or []
        return (
            render_run_detail(detail),
            artifact_dropdown_options(artifacts),
            artifacts[0].get("artifact_id") if artifacts else None,
            dcc.Markdown(
                format_artifact_table_markdown(artifacts), className="data-library-table-markdown"
            )
            if artifacts
            else None,
        )

    @app.callback(
        Output("experiments-run-artifact-preview", "children"),
        Input("experiments-run-artifact-select", "value"),
        State("experiments-repo-root", "data"),
        prevent_initial_call=False,
    )
    def preview_run_artifact(artifact_id, repo_root):
        return _preview(artifact_id, repo_root)

    # -- All artifacts (the former Data Library) ------------------------------

    @app.callback(
        Output("data-library-status", "children"),
        Output("data-library-artifact-select", "options"),
        Output("data-library-artifact-select", "value"),
        Output("data-library-artifact-type-filter", "options"),
        Output("data-library-extension-filter", "options"),
        Output("data-library-results-table", "children"),
        Input("data-library-refresh-btn", "n_clicks"),
        Input("data-library-catalog-refresh-trigger", "data"),
        Input("data-library-artifact-type-filter", "value"),
        Input("data-library-extension-filter", "value"),
        Input("data-library-run-filter", "value"),
        Input("data-library-search-input", "value"),
        Input("data-library-limit-input", "value"),
        # Opening the sub-view reloads it, so it reflects what changed since.
        Input("experiments-views", "value"),
        State("experiments-repo-root", "data"),
        prevent_initial_call=False,
    )
    def refresh_artifact_catalog(
        _clicks,
        _scan_finished,
        artifact_type,
        extension,
        run_filter,
        search,
        limit,
        _view,
        repo_root,
    ):
        # Never scans: the Rescan button starts a background job and bumps
        # data-library-catalog-refresh-trigger when it finishes (bd ReEquity-5ut.7).
        try:
            result = load_catalog_view(
                live_root=_live_root(repo_root),
                artifact_type=artifact_type or "",
                extension=extension or "",
                search=search or "",
                limit=int(limit or 100),
                run_filter=run_filter or "",
            )
            artifacts = result.get("artifacts", [])
            counts = result.get("counts", {})
            status = (
                f"Catalog loaded. Showing {len(artifacts)} artifacts. "
                f"Catalog artifacts={counts.get('data_artifacts', 0)}. "
                "No files moved or deleted."
            )
            filters = result.get("filter_options", {})
            return (
                status,
                result.get("artifact_options", []),
                artifacts[0].get("artifact_id") if artifacts else None,
                filters.get("artifact_types", []),
                filters.get("extensions", []),
                dcc.Markdown(
                    result.get("table_markdown", "No artifacts found."),
                    className="data-library-table-markdown",
                ),
            )
        except Exception as exc:
            return (f"Catalog refresh failed: {exc}",) + (no_update,) * 5

    @app.callback(
        Output("data-library-preview", "children"),
        Input("data-library-artifact-select", "value"),
        State("experiments-repo-root", "data"),
        prevent_initial_call=False,
    )
    def preview_catalog_artifact(artifact_id, repo_root):
        return _preview(artifact_id, repo_root)

    @app.callback(
        Output("data-library-scan-job-store", "data"),
        Output("data-library-scan-progress", "children"),
        Output("data-library-scan-poll", "disabled"),
        Output("data-library-scan-cancel-btn", "disabled"),
        Input("data-library-scan-btn", "n_clicks"),
        prevent_initial_call=True,
    )
    def start_catalog_scan(_clicks):
        """Start a background scan and return at once (bd ReEquity-5ut.7)."""
        manager = get_catalog_scan_job_manager()
        try:
            active = manager.active_jobs()
            if active:
                state = snapshot_to_store(active[0])
                return state, _scan_progress_children(state), False, False

            snapshot = manager.start_scan(CatalogScanRequest(live_root=str(find_live_root())))
            state = snapshot_to_store(snapshot)
            print(f"[CATALOG SCAN JOB STARTED] job_id={snapshot.job_id}", flush=True)
            return state, _scan_progress_children(state), False, False
        except Exception as exc:
            print(f"[CATALOG SCAN JOB START ERROR] {exc}", flush=True)
            return {}, [html.Div(f"Could not start the catalog scan: {exc}")], True, True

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
    def poll_catalog_scan(_intervals, _cancel_clicks, job_store, refresh_trigger):
        """Poll one scan job; stop the Interval and reload the lists when done.

        The poll starts ENABLED, so its first tick after the tab mounts adopts
        a scan still running from before a reload (bd ReEquity-guc); with
        nothing running it disables itself.
        """
        job_id = str((job_store or {}).get("job_id") or "").strip()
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
            return {}, [html.Div(f"Catalog scan job error: {exc}")], True, True, no_update

        if snapshot is None:
            return {}, [html.Div("The catalog scan job was not found.")], True, True, no_update

        state = snapshot_to_store(snapshot)
        children = _scan_progress_children(state)
        if not snapshot.done:
            return state, children, False, False, no_update

        print(
            f"[CATALOG SCAN JOB {snapshot.status.upper()}] "
            f"job_id={snapshot.job_id} message={snapshot.message}",
            flush=True,
        )
        return state, children, True, True, int(refresh_trigger or 0) + 1
