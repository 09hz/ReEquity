"""Credentials must not travel through process-global state or the browser.

bd ReEquity-5ut.6. Two separate defects:

1. The Data Library accepted the PostgreSQL SUPERUSER password in a Dash input
   and used it for CREATE DATABASE / CREATE ROLE. The password travelled in a
   normal callback payload, where it can reach browser devtools and server logs.
   Provisioning now lives only in the CLI
   (services/data_catalog/postgres_provision.py), which reads secrets from the
   environment or an interactive prompt -- never from a web form, and never
   from argv, which is visible to other users via ps.

2. Typed credentials were applied by mutating os.environ inside
   `temporary_postgres_env` and restoring it in a finally block. The restore was
   correct, but the mutation is PROCESS-GLOBAL and Dash serves callbacks
   concurrently, so one request could observe another request's credentials.
   Credentials are now passed per call via `overrides=`.

No test here connects to a database.
"""
from __future__ import annotations

import os

import pytest

from services.data_catalog.postgres_setup_service import (
    connection_overrides,
    normalize_credentials,
)
from services.database.config import load_database_config

pytestmark = pytest.mark.smoke

SENTINEL = "pg-secret-sentinel-4a91"


@pytest.fixture
def creds():
    return normalize_credentials(
        host="db.example",
        port="6543",
        database="reequity_test",
        schema="reequity",
        app_user="reequity_app",
        app_password=SENTINEL,
    )


class TestNoProcessGlobalMutation:
    def test_building_overrides_does_not_touch_environ(self, creds):
        before = dict(os.environ)
        connection_overrides(creds)
        assert dict(os.environ) == before, "building overrides mutated os.environ"

    def test_loading_config_with_overrides_does_not_touch_environ(self, creds):
        before = dict(os.environ)
        load_database_config(overrides=connection_overrides(creds))
        assert dict(os.environ) == before

    def test_the_password_never_lands_in_environ(self, creds):
        load_database_config(overrides=connection_overrides(creds))
        leaked = [k for k, v in os.environ.items() if v == SENTINEL]
        assert not leaked, f"password leaked into os.environ via {leaked}"

    def test_temporary_postgres_env_is_gone(self):
        """The env-mutating context manager must not come back."""
        import services.data_catalog.postgres_setup_service as svc

        assert not hasattr(svc, "temporary_postgres_env"), (
            "temporary_postgres_env was reintroduced; pass credentials per call "
            "with overrides= instead (bd ReEquity-5ut.6)"
        )


class TestOverridesActuallyApply:
    """Removing the env mutation must not quietly stop applying credentials."""

    def test_overrides_win_over_environment(self, creds, monkeypatch):
        monkeypatch.setenv("ALGOTRADER_DB_HOST", "wrong.host")
        monkeypatch.setenv("ALGOTRADER_DB_NAME", "wrong_db")
        monkeypatch.setenv("ALGOTRADER_DB_USER", "wrong_user")

        cfg = load_database_config(overrides=connection_overrides(creds))
        assert cfg.backend == "postgres"
        assert cfg.host == "db.example"
        assert cfg.port == 6543
        assert cfg.database == "reequity_test"
        assert cfg.user == "reequity_app"
        assert cfg.schema == "reequity"
        assert cfg.password == SENTINEL

    def test_partial_overrides_inherit_the_environment(self, monkeypatch):
        monkeypatch.setenv("ALGOTRADER_DB_HOST", "env.host")
        monkeypatch.setenv("ALGOTRADER_DB_NAME", "env_db")
        cfg = load_database_config(overrides={"backend": "postgres", "user": "only_user"})
        assert cfg.user == "only_user"
        assert cfg.host == "env.host", "a partial override discarded env values"
        assert cfg.database == "env_db"

    def test_no_overrides_behaves_exactly_as_before(self, monkeypatch):
        monkeypatch.setenv("ALGOTRADER_DB_BACKEND", "postgres")
        monkeypatch.setenv("ALGOTRADER_DB_HOST", "env.host")
        cfg = load_database_config()
        assert cfg.backend == "postgres"
        assert cfg.host == "env.host"

    def test_empty_override_values_are_ignored(self, monkeypatch):
        monkeypatch.setenv("ALGOTRADER_DB_HOST", "env.host")
        cfg = load_database_config(overrides={"host": ""})
        assert cfg.host == "env.host", "an empty override blanked a real value"

    def test_discrete_fields_beat_an_ambient_dsn(self, creds, monkeypatch):
        """ALGOTRADER_DATABASE_URL must not silently override typed fields."""
        monkeypatch.setenv("ALGOTRADER_DATABASE_URL", "postgres://wrong/wrong")
        cfg = load_database_config(overrides=connection_overrides(creds))
        assert cfg.database_url is None or cfg.database_url == ""
        assert cfg.host == "db.example"

    def test_sqlite_default_is_unaffected(self, monkeypatch):
        """The local-first default must survive this refactor."""
        monkeypatch.delenv("ALGOTRADER_DB_BACKEND", raising=False)
        assert load_database_config().backend == "sqlite"


class TestSuperuserNotReachableFromBrowser:
    def test_no_admin_password_input_in_the_ui(self, repo_root):
        ui = (
            repo_root
            / "Live"
            / "services"
            / "data_catalog"
            / "postgres_status_ui.py"
        ).read_text()
        assert "data-library-pg-admin-password" not in ui, (
            "the superuser password input is back in the browser"
        )
        assert "data-library-pg-admin-user" not in ui

    def test_callbacks_do_not_read_admin_credentials(self, repo_root):
        cb = (
            repo_root
            / "Live"
            / "services"
            / "data_catalog"
            / "postgres_status_callbacks.py"
        ).read_text()
        assert "admin_password" not in cb
        assert "setup_or_repair_database" not in cb, (
            "provisioning is reachable from a Dash callback again"
        )

    def test_provisioning_cli_exists_and_refuses_argv_passwords(self, repo_root):
        src = (
            repo_root
            / "Live"
            / "services"
            / "data_catalog"
            / "postgres_provision.py"
        ).read_text()
        # No password-accepting flags: argv is world-readable via ps.
        for flag in ("--admin-password", "--password", "--app-password"):
            assert flag not in src, f"{flag} would expose a secret via argv"
        assert "getpass" in src

    def test_cli_dry_run_makes_no_connection(self):
        from services.data_catalog.postgres_provision import main

        assert main(["--dry-run"]) == 0

    def test_cli_no_prompt_without_secrets_fails_cleanly(self, monkeypatch):
        """A provisioning script must get a non-zero exit, not a hang."""
        from services.data_catalog.postgres_provision import main

        monkeypatch.delenv("PGPASSWORD_SUPERUSER", raising=False)
        monkeypatch.delenv("REEQUITY_APP_PASSWORD", raising=False)
        assert main(["--no-prompt"]) == 2
