"""Layout for the setup form: the first-run prompt and the Settings section.

bd ReEquity-bhp. There is ONE form. It lives in a dialog at the app root, which
opens by itself on the first page load until setup is saved or skipped, and
opens from Settings ("Edit keys and connection") at any time. Settings itself
shows only the status of each key. Both render from ``registry.SETUP_KEYS``.

Secrets are write-only: password inputs, ``value=""`` always, and the status
says "set" or "not set" -- never the value, not even the last characters.
"""

from __future__ import annotations

import os
from typing import Any

from dash import dcc, html

from services.net.redaction import redact_url_secrets

from .registry import GROUP_NOTES, GROUPS, SetupKey, keys_in_group

MODAL_ID = "setup-keys-modal"
FIELD_TYPE = "setup-keys-field"
SAVE_ID = "setup-keys-save"
SKIP_ID = "setup-keys-skip"
MESSAGE_ID = "setup-keys-message"
RESULT_STORE_ID = "setup-keys-result"
OPEN_ID = "setup-keys-open"
OPEN_REQUEST_ID = "setup-keys-open-request"
STATUS_ID = "setup-keys-status"

DIALOG_TITLE = "Connect your data sources"

MODAL_OPEN = "setup-keys-modal"
MODAL_HIDDEN = "setup-keys-modal setup-keys-modal-hidden"

SET = "set"
NOT_SET = "not set"


def field_id(name: str) -> dict[str, str]:
    return {"type": FIELD_TYPE, "key": name}


def applies_text(key: SetupKey) -> str:
    return "Applies on restart." if key.restart else "Applies immediately."


def key_status(key: SetupKey) -> str:
    """What the browser may know about ``key``'s current value."""
    value = str(os.environ.get(key.name, "") or "").strip()
    if key.secret:
        if value:
            return SET
        if key.name == "LLM_API_KEY" and str(os.environ.get("OPENAI_API_KEY", "") or "").strip():
            return f"{NOT_SET} (OPENAI_API_KEY is {SET} and is used)"
        return NOT_SET
    if not value:
        return NOT_SET
    return redact_url_secrets(value) if key.redact_display else value


def render_key_status() -> list[Any]:
    rows: list[Any] = []
    for group in GROUPS:
        rows.append(html.Div(group, className="setup-keys-status-group"))
        for key in keys_in_group(group):
            rows.append(
                html.Div(
                    [
                        html.Div(key.label, className="settings-title"),
                        html.Div(key_status(key), className="settings-row-value"),
                        html.Div(
                            f"{key.name} - {key.consumer}. {applies_text(key)}",
                            className="settings-row-note",
                        ),
                    ],
                    className="settings-row",
                )
            )
    return rows


def _control(key: SetupKey) -> Any:
    if key.choices:
        return dcc.Dropdown(
            id=field_id(key.name),
            options=[{"label": c, "value": c} for c in key.choices],
            value=None,
            clearable=True,
            placeholder="unchanged",
            className=key.width,
        )
    return dcc.Input(
        id=field_id(key.name),
        type="password" if key.secret else "text",
        value="",
        placeholder=key.placeholder or "unchanged",
        autoComplete="new-password" if key.secret else "off",
        spellCheck=False,
        className=key.width,
    )


def _field(key: SetupKey) -> html.Div:
    return html.Div(
        [
            html.Div(key.label, className="setup-keys-label"),
            _control(key),
            html.Div(
                f"{key.name} - {key.consumer}. {applies_text(key)}",
                className="setup-keys-hint",
            ),
        ],
        className="setup-keys-field",
    )


def _group(group: str) -> html.Fieldset:
    note = GROUP_NOTES.get(group)
    return html.Fieldset(
        [html.Legend(group, className="setup-keys-legend")]
        + ([html.Div(note, className="setup-keys-hint")] if note else [])
        + [_field(key) for key in keys_in_group(group)],
        className="setup-keys-group",
    )


def build_setup_keys_layout() -> html.Div:
    """The dialog, hidden until a callback opens it, plus its stores."""
    return html.Div(
        [
            dcc.Store(id=RESULT_STORE_ID, data=None),
            dcc.Store(id=OPEN_REQUEST_ID, data=0),
            html.Div(
                html.Div(
                    [
                        html.H2(DIALOG_TITLE, className="settings-title"),
                        html.P(
                            "Keys are saved to your local .env file and never shown "
                            "again in the browser. Leave a field blank to keep its "
                            "current value. You can change these any time in Settings.",
                            className="settings-muted",
                        ),
                        *[_group(group) for group in GROUPS],
                        html.Div(
                            id=MESSAGE_ID, className="setup-keys-message", **{"aria-live": "polite"}
                        ),
                        html.Div(
                            [
                                html.Button(
                                    "Save", id=SAVE_ID, n_clicks=0, className="primary-button"
                                ),
                                html.Button(
                                    "Skip for now",
                                    id=SKIP_ID,
                                    n_clicks=0,
                                    className="secondary-button",
                                ),
                            ],
                            className="setup-keys-actions",
                        ),
                    ],
                    className="setup-keys-dialog",
                    role="dialog",
                    **{"aria-modal": "true", "aria-label": DIALOG_TITLE},
                ),
                id=MODAL_ID,
                className=MODAL_HIDDEN,
            ),
        ]
    )


def build_setup_keys_settings_section() -> list[Any]:
    """The Settings "API keys and identity" body: status rows and the edit button."""
    return [
        html.Div(render_key_status(), id=STATUS_ID),
        html.Div(
            html.Button(
                "Edit keys and connection", id=OPEN_ID, n_clicks=0, className="secondary-button"
            ),
            className="setup-keys-actions",
        ),
    ]
