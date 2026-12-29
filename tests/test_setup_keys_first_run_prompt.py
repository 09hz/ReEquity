"""The first-run prompt shows only until setup is saved or skipped (bd ReEquity-bhp)."""

from __future__ import annotations

import os

import pytest
from setup_keys_support import isolate

from services.config.env_loader import load_env_file
from services.setup_keys import callbacks as cb
from services.setup_keys.env_file import (
    SETUP_STATUS_VAR,
    first_run_pending,
    mark_setup_skipped,
    save_setup_values,
)
from services.setup_keys.ui import (
    MODAL_HIDDEN,
    MODAL_OPEN,
    OPEN_REQUEST_ID,
    RESULT_STORE_ID,
    SKIP_ID,
)

#: How Dash 4 reports the page-load call: triggered by the result store, data None.
PAGE_LOAD = RESULT_STORE_ID


@pytest.fixture
def env_path(tmp_path, monkeypatch):
    return isolate(monkeypatch, tmp_path)


def _reload_like_a_restart(path, monkeypatch):
    monkeypatch.delenv(SETUP_STATUS_VAR, raising=False)
    load_env_file(path, override=True)


def test_shown_on_a_fresh_install(env_path):
    assert first_run_pending()
    assert cb.modal_class_for(PAGE_LOAD, 0, 0, None) == MODAL_OPEN
    assert cb.modal_class_for(None, 0, 0, None) == MODAL_OPEN


def test_settings_button_and_skip_at_zero_clicks_are_page_loads_too(env_path, monkeypatch):
    assert cb.modal_class_for(SKIP_ID, 0, 0, None) == MODAL_OPEN
    assert not env_path.exists(), "an unclicked Skip must not record a skip"
    monkeypatch.setenv(SETUP_STATUS_VAR, "saved")
    assert cb.modal_class_for(OPEN_REQUEST_ID, 0, 0, None) == MODAL_HIDDEN


def test_skip_hides_it_and_it_stays_hidden_after_restart(env_path, monkeypatch):
    assert cb.modal_class_for(SKIP_ID, 0, 1, None) == MODAL_HIDDEN
    assert f'{SETUP_STATUS_VAR}="skipped"' in env_path.read_text(encoding="utf-8")

    _reload_like_a_restart(env_path, monkeypatch)
    assert not first_run_pending()
    assert cb.modal_class_for(PAGE_LOAD, 0, 0, None) == MODAL_HIDDEN


def test_save_hides_it_and_it_stays_hidden_after_restart(env_path, monkeypatch):
    assert save_setup_values({"FRED_API_KEY": "abc"}).ok

    _reload_like_a_restart(env_path, monkeypatch)
    assert os.environ[SETUP_STATUS_VAR] == "saved"
    assert cb.modal_class_for(PAGE_LOAD, 0, 0, None) == MODAL_HIDDEN


def test_skip_after_save_does_not_downgrade(env_path):
    save_setup_values({"FRED_API_KEY": "abc"})
    mark_setup_skipped()
    assert f'{SETUP_STATUS_VAR}="saved"' in env_path.read_text(encoding="utf-8")


def test_settings_can_always_reopen_it(env_path):
    save_setup_values({"FRED_API_KEY": "abc"})
    assert cb.modal_class_for(OPEN_REQUEST_ID, 1, 0, None) == MODAL_OPEN


def test_blank_or_failed_save_does_not_mark_setup_done(env_path):
    cb.submit_setup_form(1, [""] * len(cb.form_keys()))
    assert first_run_pending()
    values = ["bad" if k.name == "IBKR_PORT" else "" for k in cb.form_keys()]
    cb.submit_setup_form(2, values)
    assert first_run_pending()
    assert not env_path.exists()
