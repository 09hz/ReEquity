"""Callbacks for the setup form (bd ReEquity-bhp).

Four callbacks, all reading the one registry:

* ``control_setup_modal`` opens the dialog on the first page load while setup
  is neither saved nor skipped, on a request from Settings, and closes it on
  "Skip for now" or a successful save.
* ``request_setup_modal`` turns the Settings button into a root-level store
  write, so every input of ``control_setup_modal`` is always mounted (the
  Settings tab is not, until it is selected).
* ``submit_setup_form`` validates and saves. It returns key names and a status
  line, and clears the fields -- it never returns a value it was given or read.
* ``render_setup_status`` refreshes the Settings status rows.
"""

from __future__ import annotations

from typing import Any

from dash import ALL, Input, Output, State, ctx, no_update
from dash.exceptions import PreventUpdate

from .env_file import first_run_pending, mark_setup_skipped, save_setup_values
from .registry import GROUPS, SetupKey, keys_in_group
from .ui import (
    FIELD_TYPE,
    MESSAGE_ID,
    MODAL_HIDDEN,
    MODAL_ID,
    MODAL_OPEN,
    OPEN_ID,
    OPEN_REQUEST_ID,
    RESULT_STORE_ID,
    SKIP_ID,
    STATUS_ID,
    SAVE_ID,
    render_key_status,
)

SETTINGS_SCREEN = "settings"


def form_keys() -> list[SetupKey]:
    """Keys in the order the form lays them out, which is the order ALL yields."""
    return [key for group in GROUPS for key in keys_in_group(group)]


def modal_class_for(trigger: Any, open_request: Any, skip_clicks: Any, result: Any) -> Any:
    """The dialog's class for one firing.

    Decided by the VALUES, not only the trigger: Dash 4 reports the page-load
    call as triggered by an input (the result store, data None), so "no
    trigger" never identifies the first load.
    """
    if trigger == SKIP_ID and skip_clicks:
        mark_setup_skipped()
        return MODAL_HIDDEN
    if trigger == OPEN_REQUEST_ID and open_request:
        return MODAL_OPEN
    if trigger == RESULT_STORE_ID and isinstance(result, dict):
        return MODAL_HIDDEN if result.get("ok") else no_update
    # Page load.
    return MODAL_OPEN if first_run_pending() else MODAL_HIDDEN


def control_setup_modal(open_request: Any, skip_clicks: Any, result: Any) -> Any:
    return modal_class_for(ctx.triggered_id, open_request, skip_clicks, result)


def request_setup_modal(n_clicks: Any) -> Any:
    if not n_clicks:
        raise PreventUpdate
    return n_clicks


def _names(names: list[str]) -> str:
    return ", ".join(names)


def submit_setup_form(n_clicks: Any, values: list[Any] | None) -> tuple[Any, Any, Any]:
    """(result store, message, field values). Never echoes a value."""
    if not n_clicks:
        raise PreventUpdate
    keys = form_keys()
    submitted = dict(zip([key.name for key in keys], list(values or []), strict=True))
    keep = [no_update] * len(keys)
    try:
        result = save_setup_values(submitted)
    except OSError as exc:
        return (
            {"ok": False, "nonce": n_clicks},
            f"Not saved: could not write the .env file ({type(exc).__name__}).",
            keep,
        )

    if result.errors:
        detail = "; ".join(f"{name} {reason}" for name, reason in result.errors.items())
        return {"ok": False, "nonce": n_clicks}, f"Not saved: {detail}.", keep
    if not result.saved:
        return {"ok": False, "nonce": n_clicks}, "Nothing to save: every field was blank.", keep

    message = f"Saved {_names(result.saved)} to {result.path}."
    if result.restart_required:
        message += f" {_names(result.restart_required)}: applies on restart."
    cleared = [None if key.choices else "" for key in keys]
    return {"ok": True, "nonce": n_clicks}, message, cleared


def status_panel_for(trigger: Any, screen: Any, result: Any) -> list[Any]:
    saved_now = trigger == RESULT_STORE_ID and isinstance(result, dict)
    if not saved_now and screen != SETTINGS_SCREEN:
        raise PreventUpdate
    return render_key_status()


def render_setup_status(screen: Any, result: Any) -> list[Any]:
    return status_panel_for(ctx.triggered_id, screen, result)


def register_setup_keys_callbacks(app) -> None:
    app.callback(
        Output(MODAL_ID, "className"),
        Input(OPEN_REQUEST_ID, "data"),
        Input(SKIP_ID, "n_clicks"),
        Input(RESULT_STORE_ID, "data"),
    )(control_setup_modal)

    app.callback(
        Output(OPEN_REQUEST_ID, "data"),
        Input(OPEN_ID, "n_clicks"),
        prevent_initial_call=True,
    )(request_setup_modal)

    app.callback(
        Output(RESULT_STORE_ID, "data"),
        Output(MESSAGE_ID, "children"),
        Output({"type": FIELD_TYPE, "key": ALL}, "value"),
        Input(SAVE_ID, "n_clicks"),
        State({"type": FIELD_TYPE, "key": ALL}, "value"),
        prevent_initial_call=True,
    )(submit_setup_form)

    app.callback(
        Output(STATUS_ID, "children"),
        Input("main-tabs", "value"),
        Input(RESULT_STORE_ID, "data"),
    )(render_setup_status)
