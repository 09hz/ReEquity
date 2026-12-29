"""No setup-keys callback or layout ever sends a stored secret to the browser.

bd ReEquity-bhp, SECURITY. Secrets are write-only: the secret is placed in the
environment AND submitted through the form, then every value every callback
returns, and every layout the browser receives, is serialised and searched for
it.
"""

from __future__ import annotations

import inspect
import json

import pytest
from dash import no_update
from dash.exceptions import PreventUpdate

from services.setup_keys import callbacks as cb
from setup_keys_support import isolate

from services.setup_keys.registry import KEYS_BY_NAME
from services.setup_keys.ui import (
    FIELD_TYPE,
    MODAL_HIDDEN,
    OPEN_REQUEST_ID,
    RESULT_STORE_ID,
    SKIP_ID,
    build_setup_keys_layout,
    build_setup_keys_settings_section,
    key_status,
)

FRED_SECRET = "fredSECRETvalue0000000000000ABCD"
LLM_SECRET = "sk-llmSECRETvalue-WXYZ"
URL_SECRET = "urlSECRETtoken9876"
SECRETS = (FRED_SECRET, LLM_SECRET, URL_SECRET)


def _text(value) -> str:
    def default(obj):
        if hasattr(obj, "to_plotly_json"):
            return obj.to_plotly_json()
        return repr(obj)

    return json.dumps(value, default=default)


def _assert_clean(value, where: str) -> None:
    text = _text(value)
    for secret in SECRETS:
        assert secret not in text, f"{where} returned a stored secret"
        assert secret[-4:] not in text, f"{where} returned the tail of a secret"


@pytest.fixture
def secrets_set(tmp_path, monkeypatch):
    path = isolate(monkeypatch, tmp_path)
    monkeypatch.setenv("FRED_API_KEY", FRED_SECRET)
    monkeypatch.setenv("LLM_API_KEY", LLM_SECRET)
    monkeypatch.setenv("OPENAI_API_KEY", LLM_SECRET)
    monkeypatch.setenv("LLM_BASE_URL", f"https://api.example.test/v1?key={URL_SECRET}")
    return path


def _form_values(fred=FRED_SECRET, port="4002"):
    values = []
    for key in cb.form_keys():
        values.append(
            {"FRED_API_KEY": fred, "LLM_API_KEY": LLM_SECRET, "IBKR_PORT": port}.get(key.name, "")
        )
    return values


def _call(fn, *args):
    try:
        return fn(*args)
    except PreventUpdate:
        return None


def test_every_registered_setup_callback_is_walked(app_module):
    """The walk below must cover every callback this package registers."""
    registered = set()
    for entry in app_module.app.callback_map.values():
        fn = entry.get("callback")
        if fn is not None and inspect.unwrap(fn).__module__ == cb.__name__:
            registered.add(inspect.unwrap(fn).__name__)
    assert registered == {
        "control_setup_modal",
        "request_setup_modal",
        "submit_setup_form",
        "render_setup_status",
    }


def test_no_callback_output_carries_a_secret(secrets_set):
    outputs = []
    # submit_setup_form: success, validation failure, nothing to save
    outputs.append(("submit ok", _call(cb.submit_setup_form, 1, _form_values())))
    outputs.append(("submit invalid", _call(cb.submit_setup_form, 2, _form_values(port="bad"))))
    outputs.append(("submit blank", _call(cb.submit_setup_form, 3, [""] * len(cb.form_keys()))))
    # control_setup_modal, through every trigger it handles
    for trigger, request, skips, result in (
        (RESULT_STORE_ID, 0, 0, None),
        (OPEN_REQUEST_ID, 1, 0, None),
        (RESULT_STORE_ID, 0, 0, {"ok": True, "nonce": 1}),
        (SKIP_ID, 0, 1, None),
    ):
        outputs.append((f"modal {trigger}", cb.modal_class_for(trigger, request, skips, result)))
    outputs.append(("request", _call(cb.request_setup_modal, 1)))
    # render_setup_status, both triggers
    outputs.append(("status tab", _call(cb.status_panel_for, "main-tabs", "settings", None)))
    outputs.append(
        ("status save", _call(cb.status_panel_for, RESULT_STORE_ID, "research", {"ok": True}))
    )

    for where, value in outputs:
        _assert_clean(value, where)

    ok = outputs[0][1]
    assert ok[0] == {"ok": True, "nonce": 1}
    assert all(v in ("", None) for v in ok[2]), "a successful save clears every field"
    assert outputs[1][1][2] == [no_update] * len(cb.form_keys()), "a failed save echoes nothing"


def test_layouts_never_carry_a_secret_and_secrets_are_password_inputs(secrets_set):
    from ui.settings_ui import build_settings_tab

    _assert_clean(build_setup_keys_layout(), "dialog layout")
    _assert_clean(build_setup_keys_settings_section(), "settings section")
    _assert_clean(build_settings_tab(), "settings tab")

    found = {}

    def walk(node):
        if isinstance(node, (list, tuple)):
            for item in node:
                walk(item)
            return
        cid = getattr(node, "id", None)
        if isinstance(cid, dict) and cid.get("type") == FIELD_TYPE:
            found[cid["key"]] = node
        walk(getattr(node, "children", None) or [])

    walk(build_setup_keys_layout())
    assert set(found) == set(KEYS_BY_NAME), "the form renders exactly the registry"
    assert [k.name for k in cb.form_keys()] == list(found), "ALL order matches form_keys()"
    for name, node in found.items():
        assert node.value in ("", None), f"{name} is pre-filled"
        if KEYS_BY_NAME[name].secret:
            assert node.type == "password", f"{name} is not a password input"


def test_status_says_set_or_not_set_only(secrets_set, monkeypatch):
    assert key_status(KEYS_BY_NAME["FRED_API_KEY"]) == "set"
    assert URL_SECRET not in key_status(KEYS_BY_NAME["LLM_BASE_URL"])
    monkeypatch.delenv("LLM_API_KEY")
    assert key_status(KEYS_BY_NAME["LLM_API_KEY"]).startswith("not set (OPENAI_API_KEY is set")
    monkeypatch.delenv("FRED_API_KEY")
    assert key_status(KEYS_BY_NAME["FRED_API_KEY"]) == "not set"


def test_modal_states(secrets_set):
    assert cb.modal_class_for(RESULT_STORE_ID, 0, 0, {"ok": False}) is no_update
    assert cb.modal_class_for(RESULT_STORE_ID, 0, 0, {"ok": True}) == MODAL_HIDDEN


def test_status_panel_renders_on_settings_or_after_a_save_only(secrets_set):
    with pytest.raises(PreventUpdate):
        cb.status_panel_for(RESULT_STORE_ID, "newsroom", None)  # page load
    with pytest.raises(PreventUpdate):
        cb.status_panel_for("main-tabs", "newsroom", None)
    assert cb.status_panel_for(RESULT_STORE_ID, "newsroom", {"ok": True})
