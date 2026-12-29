"""The first-run setup dialog, end to end in headless Chromium (bd ReEquity-bhp).

Boots its own app with NO setup flag and REEQUITY_ENV_FILE pointing at a temp
file, so the real .env is neither loaded nor written. Checks: the dialog
appears on first load, saves to that temp file (chmod 600), does not reappear
on reload, and Settings reports the key "set" -- with the secret absent from
the page and from every callback response the browser received.
"""

from __future__ import annotations

import re
import stat

import pytest
from conftest import open_app_page, serve_app

pytestmark = [pytest.mark.browser, pytest.mark.slow]

SECRET = "browserFREDsecret000000000000QZ9"


@pytest.fixture(scope="module")
def first_run_app(tmp_path_factory, safety_env):
    root = tmp_path_factory.mktemp("first_run")
    env_file = root / "setup.env"
    overrides = {**safety_env, "REEQUITY_SETUP_STATUS": None, "REEQUITY_ENV_FILE": str(env_file)}
    with serve_app(overrides, root / "app.log") as app:
        yield app, env_file


def test_first_run_dialog_saves_once_and_settings_shows_set(chromium, first_run_app):
    app, env_file = first_run_app
    assert app.health is not None and app.health[0] == app.health[1], app.log_path

    with open_app_page(chromium, app.url) as app_page:
        page = app_page.page
        responses: list[str] = []
        page.on(
            "response",
            lambda r: responses.append(r.text()) if "_dash-update-component" in r.url else None,
        )

        dialog = page.locator("#setup-keys-modal")
        dialog.wait_for(state="visible", timeout=10_000)
        assert page.get_by_role("dialog", name="Connect your data sources").is_visible()

        fred = page.locator('input[id*="FRED_API_KEY"]')
        assert fred.get_attribute("type") == "password"
        assert fred.input_value() == ""
        fred.fill(SECRET)
        page.locator('input[id*="IBKR_PORT"]').fill("4002")
        page.locator("#setup-keys-save").click()
        dialog.wait_for(state="hidden", timeout=10_000)
        app_page.settle()

        saved = env_file.read_text(encoding="utf-8")
        assert f'FRED_API_KEY="{SECRET}"' in saved
        assert 'IBKR_PORT="4002"' in saved
        assert 'REEQUITY_SETUP_STATUS="saved"' in saved
        assert stat.S_IMODE(env_file.stat().st_mode) == 0o600

        page.reload()
        page.wait_for_selector("#nav-groups .tab")
        app_page.settle()
        assert not dialog.is_visible(), "the dialog came back after setup was saved"

        page.locator("#nav-groups .tab", has_text=re.compile("^settings$", re.I)).click()
        app_page.settle()
        status = page.locator("#setup-keys-status")
        status.wait_for(state="visible")
        fred_row = status.locator(".settings-row", has_text="FRED API key")
        assert fred_row.locator(".settings-row-value").inner_text().strip() == "set"
        port_row = status.locator(".settings-row", has_text="IBKR port")
        assert port_row.locator(".settings-row-value").inner_text().strip() == "4002"
        assert "Applies on restart" in port_row.inner_text()

        page.locator("#setup-keys-open").click()
        dialog.wait_for(state="visible", timeout=10_000)
        assert page.locator('input[id*="FRED_API_KEY"]').input_value() == ""

        assert SECRET not in page.content()
        assert responses, "no callback responses were captured"
        assert not [r for r in responses if SECRET in r], "a callback sent the secret back"
        assert not app_page.errors, app_page.errors
