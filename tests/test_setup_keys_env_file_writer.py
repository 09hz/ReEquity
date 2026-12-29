"""The setup form writes the .env safely (bd ReEquity-bhp).

Every test writes under ``tmp_path`` and points REEQUITY_ENV_FILE there; none
can reach the real .env.
"""

from __future__ import annotations

import os
import stat
from pathlib import Path

import pytest

from services.config import env_loader
from services.config.env_loader import discover_app_env_files, load_env_file
from services.setup_keys import env_file
from services.setup_keys.env_file import (
    SETUP_STATUS_VAR,
    EnvValueError,
    save_setup_values,
    target_env_file,
    write_env_values,
)
from setup_keys_support import isolate

# The tab after SOMETHING_ELSE proves trailing whitespace survives byte for byte.
EXISTING = """\
# ReEquity local settings
# keep this comment

MARKET_DATA_PROVIDER=ibkr
export FRED_API_KEY=old-key
SOMETHING_ELSE='untouched value'\t
not a kv line
"""


@pytest.fixture(autouse=True)
def isolated_env(tmp_path, monkeypatch):
    """No test here may touch the real .env or leak keys into the session."""
    isolate(monkeypatch, tmp_path)


def test_writer_keeps_comments_and_unrelated_lines_and_rewrites_in_place(tmp_path):
    path = tmp_path / ".env"
    path.write_text(EXISTING, encoding="utf-8")

    write_env_values(path, {"FRED_API_KEY": "new-key", "LLM_MODEL": "llama3.1"})

    lines = path.read_text(encoding="utf-8").splitlines()
    original = EXISTING.splitlines()
    assert lines[:4] == original[:4]
    assert lines[4] == 'export FRED_API_KEY="new-key"', "rewritten in place, export kept"
    assert lines[5:7] == original[5:7], "unrelated lines are kept byte for byte"
    assert lines[7] == 'LLM_MODEL="llama3.1"', "a new key is appended"
    assert len(lines) == 8


def test_written_values_read_back_through_the_app_loader(tmp_path, monkeypatch):
    path = tmp_path / ".env"
    tricky = 'has "double" quotes and = signs'
    write_env_values(path, {"LLM_MODEL": tricky, "LLM_BASE_URL": "http://h:1/v1?a=b#c"})

    load_env_file(path, override=True)

    assert os.environ["LLM_MODEL"] == tricky
    assert os.environ["LLM_BASE_URL"] == "http://h:1/v1?a=b#c"


def test_file_is_private_and_replaced_atomically(tmp_path):
    path = tmp_path / ".env"
    path.write_text("A=1\n", encoding="utf-8")
    os.chmod(path, 0o644)

    write_env_values(path, {"FRED_API_KEY": "k"})

    assert stat.S_IMODE(path.stat().st_mode) == 0o600
    assert sorted(p.name for p in tmp_path.iterdir()) == [".env"], "no temp file left behind"


def test_failed_write_leaves_the_original_untouched(tmp_path, monkeypatch):
    path = tmp_path / ".env"
    path.write_text(EXISTING, encoding="utf-8")

    def boom(src, dst):
        raise OSError("disk full")

    monkeypatch.setattr(env_file.os, "replace", boom)
    with pytest.raises(OSError):
        write_env_values(path, {"FRED_API_KEY": "new"})

    assert path.read_text(encoding="utf-8") == EXISTING
    assert sorted(p.name for p in tmp_path.iterdir()) == [".env"]


@pytest.mark.parametrize("bad", ["two\nlines", "carriage\rreturn", "both ' and \" quotes"])
def test_values_that_cannot_be_one_env_line_are_refused(tmp_path, bad):
    with pytest.raises(EnvValueError):
        write_env_values(tmp_path / ".env", {"LLM_MODEL": bad})
    assert not (tmp_path / ".env").exists()


def test_save_skips_blanks_validates_all_or_nothing(tmp_path):
    path = tmp_path / ".env"
    path.write_text(EXISTING, encoding="utf-8")

    result = save_setup_values({"FRED_API_KEY": "abc", "IBKR_PORT": "not-a-port"}, path)

    assert not result.ok and "IBKR_PORT" in result.errors
    assert path.read_text(encoding="utf-8") == EXISTING, "nothing written when any field is bad"
    assert "FRED_API_KEY" not in os.environ

    result = save_setup_values(
        {"FRED_API_KEY": "abc", "LLM_MODEL": "  ", "IBKR_PORT": "4002"}, path
    )

    assert result.ok
    assert result.saved == ["FRED_API_KEY", "IBKR_PORT"]
    assert result.restart_required == ["IBKR_PORT"]
    assert os.environ["FRED_API_KEY"] == "abc", "lazily-read consumers see it without restart"
    assert os.environ[SETUP_STATUS_VAR] == "saved"
    assert "LLM_MODEL" not in path.read_text(encoding="utf-8"), "blank means unchanged"


def test_save_refuses_out_of_range_port_and_unknown_choice(tmp_path):
    result = save_setup_values({"IBKR_PORT": "70000", "LLM_PROVIDER": "tradier"}, tmp_path / ".env")
    assert set(result.errors) == {"IBKR_PORT", "LLM_PROVIDER"}
    assert not (tmp_path / ".env").exists()


def test_a_bare_contact_email_becomes_a_user_agent(tmp_path):
    save_setup_values({"REEQUITY_USER_AGENT": "me@example.org"}, tmp_path / ".env")
    assert os.environ["REEQUITY_USER_AGENT"].endswith("(me@example.org)")
    assert os.environ["REEQUITY_USER_AGENT"].startswith("ReEquity/")

    save_setup_values({"REEQUITY_USER_AGENT": "Acme Research admin@acme.test"}, tmp_path / ".env")
    assert os.environ["REEQUITY_USER_AGENT"] == "Acme Research admin@acme.test"


def test_override_names_the_only_file_loaded_and_saved(tmp_path, monkeypatch):
    target = tmp_path / "isolated.env"
    assert target_env_file() == target.resolve()
    assert discover_app_env_files() == [], (
        "a missing override file loads nothing, not the real .env"
    )

    target.write_text("X=1\n", encoding="utf-8")
    assert discover_app_env_files() == [target.resolve()]


def test_without_override_save_targets_the_file_that_wins_at_load(tmp_path, monkeypatch):
    monkeypatch.delenv("REEQUITY_ENV_FILE")
    first, last = tmp_path / "a.env", tmp_path / "b.env"
    monkeypatch.setattr(env_file, "discover_app_env_files", lambda: [first, last])
    assert target_env_file() == last, "load_app_env(override=True) lets the last file win"

    monkeypatch.setattr(env_file, "discover_app_env_files", lambda: [])
    assert target_env_file() == Path(env_loader.__file__).resolve().parents[3] / ".env"


def test_env_files_are_gitignored(repo_root):
    import subprocess

    for rel in (".env", "Live/.env"):
        proc = subprocess.run(
            ["git", "check-ignore", "-q", rel], cwd=repo_root, capture_output=True, check=False
        )
        assert proc.returncode == 0, f"{rel} is not gitignored"
