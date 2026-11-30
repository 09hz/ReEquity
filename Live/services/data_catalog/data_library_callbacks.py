from __future__ import annotations

from dash import Input, Output, State, callback_context, no_update

from .data_library_queries import get_artifact_preview, refresh_or_scan_catalog
from .postgres_status_callbacks import register_postgres_status_callbacks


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
        Input("data-library-scan-btn", "n_clicks"),
        Input("data-library-artifact-type-filter", "value"),
        Input("data-library-extension-filter", "value"),
        Input("data-library-search-input", "value"),
        Input("data-library-limit-input", "value"),
        State("main-tabs", "value"),
        prevent_initial_call=False,
    )
    def _refresh_data_library(refresh_clicks, scan_clicks, artifact_type, extension, search, limit, _main_tab):
        trigger = ""
        try:
            trigger = callback_context.triggered[0]["prop_id"].split(".")[0] if callback_context.triggered else ""
        except Exception:
            trigger = ""

        do_scan = trigger == "data-library-scan-btn"

        try:
            result = refresh_or_scan_catalog(
                do_scan=do_scan,
                artifact_type=artifact_type or "",
                extension=extension or "",
                search=search or "",
                limit=int(limit or 100),
            )
            artifacts = result.get("artifacts", [])
            scan_result = result.get("scan_result")
            counts = result.get("counts", {})

            if scan_result:
                status = (
                    f"Scan complete. Status={scan_result.get('status')}. "
                    f"Indexed={scan_result.get('files_indexed')} of {scan_result.get('files_seen')} files. "
                    f"Catalog artifacts={counts.get('data_artifacts', 0)}."
                )
            else:
                status = (
                    f"Catalog loaded. Showing {len(artifacts)} artifacts. "
                    f"Catalog artifacts={counts.get('data_artifacts', 0)}. "
                    "No files moved or deleted."
                )

            table_markdown = result.get("table_markdown", "No artifacts found.")
            from dash import dcc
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
