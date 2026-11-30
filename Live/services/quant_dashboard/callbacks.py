"""Quant Dashboard callback registration.

Moved out of the ``_v24_8_3_*`` block in ``Live/app.py`` with its behaviour
unchanged (bd ReEquity-3d0.1).

What used to be in this file (bd ReEquity-68o.1) drove the pre-828355c screen
and could not run at all:

* it imported ``services.data_catalog.quant_dashboard_callbacks``, the module
  commit 828355c deleted on purpose, so ``_original_register`` was ``None``
  and ``register_quant_dashboard_callbacks()`` raised ``RuntimeError`` on the
  first line of every call;
* its ``_render_modules`` callback read a name ``market`` that was never a
  parameter of the function - a ``NameError`` waiting behind a call that could
  never happen;
* it targeted ``quant-dashboard-refresh`` / ``-backend`` / ``-limit``, ids
  which no layout in the tree has ever emitted.

See ``ui.py`` for the full history. Read-only: this loads a payload and
renders it, with no writes and no broker calls (bd ReEquity-8ez).
"""

from __future__ import annotations

from dash import Input, Output

from services.quant_dashboard.queries import load_quant_dashboard
from services.quant_dashboard.ui import (
    coerce_payload,
    find_repo_root,
    render_counts,
    render_section_table,
    render_status,
)

__all__ = ["register_quant_dashboard_callbacks"]

_REGISTERED_FLAG = "_quant_dashboard_callbacks_registered"


def register_quant_dashboard_callbacks(app) -> None:
    """Register the Quant Dashboard refresh callback, once per app.

    The idempotence flag is carried over from the inline block: ``app.py``
    imported it from a module-level ``try`` that could run twice under
    reloaders, and a second registration would make Dash raise on duplicate
    outputs.
    """
    if getattr(app, _REGISTERED_FLAG, False):
        return

    @app.callback(
        Output("quant-dashboard-native-status", "children"),
        Output("quant-dashboard-native-counts", "children"),
        Output("quant-dashboard-native-sections", "children"),
        Input("quant-dashboard-native-refresh", "n_clicks"),
        Input("quant-dashboard-native-backend", "value"),
        Input("quant-dashboard-row-limit", "value"),
        Input("quant-dashboard-native-repo-root", "data"),
        prevent_initial_call=False,
    )
    def refresh_quant_dashboard(_n_clicks, selected_backend, selected_limit, selected_repo_root):
        payload = load_quant_dashboard(
            repo_root=selected_repo_root or str(find_repo_root()),
            backend=selected_backend or "sqlite",
            limit=selected_limit or 10,
        )
        data = coerce_payload(payload)
        sections = data.get("sections") or {}
        return (
            render_status(data),
            render_counts(data.get("counts") or {}),
            [render_section_table(key, rows) for key, rows in sections.items()],
        )

    setattr(app, _REGISTERED_FLAG, True)
