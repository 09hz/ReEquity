"""Shared isolation for the setup keys tests (bd ReEquity-bhp)."""

from __future__ import annotations

from pathlib import Path

import pytest

from services.setup_keys.env_file import SETUP_STATUS_VAR
from services.setup_keys.registry import KEYS_BY_NAME

#: Everything a save may write into os.environ, plus the consumers' fallbacks.
TOUCHED = (*KEYS_BY_NAME, SETUP_STATUS_VAR, "OPENAI_API_KEY", "SEC_USER_AGENT")


def unset(monkeypatch: pytest.MonkeyPatch, name: str) -> None:
    """Remove ``name`` AND restore it after the test.

    ``monkeypatch.delenv(name, raising=False)`` records nothing when the
    variable is absent, so a value the code under test sets afterwards would
    leak into every later test. Setting first makes monkeypatch remember the
    variable was absent.
    """
    monkeypatch.setenv(name, "")
    monkeypatch.delenv(name)


def isolate(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Path:
    """Point saves at a temp .env and clear every key a save can touch."""
    path = tmp_path / "isolated.env"
    monkeypatch.setenv("REEQUITY_ENV_FILE", str(path))
    for name in TOUCHED:
        unset(monkeypatch, name)
    return path
