"""IBKR connection settings must actually be read (bd ReEquity-04q, bd ReEquity-37j.5).

Live/ui/settings_ui.py displayed IBKR host, port and client ID as
configuration while Live/app.py hardcoded RealTimeIB(host="127.0.0.1",
port=4001) and never read any of them. Two beads described this from the two
ends - a Settings panel showing dead values, and documented ports that had no
effect. One fix closes both.

These tests assert on resolved values and on the app's actual call, not on
source text.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from services.market_data.provider_factory import (
    DEFAULT_IBKR_HOST,
    DEFAULT_IBKR_PORT,
    IBKRSettingsError,
    get_ibkr_connection_settings,
)

REPO_ROOT = Path(__file__).resolve().parents[1]


def test_defaults_are_unchanged_when_nothing_is_set() -> None:
    """IBKR is a required dependency by design; the default must stay a real gateway.

    AGENTS.md forbids softening this - no defaulting to csv, no lazy connect.
    """
    host, port, client_id = get_ibkr_connection_settings(env={})
    assert host == "127.0.0.1"
    assert port == 4001
    assert client_id is None, "an unset client id must stay None so RealTimeIB randomises it"
    assert (DEFAULT_IBKR_HOST, DEFAULT_IBKR_PORT) == ("127.0.0.1", 4001)


@pytest.mark.parametrize(
    "port_text,expected",
    [("7497", 7497), ("7496", 7496), ("4002", 4002), ("4001", 4001)],
    ids=["tws-paper", "tws-live", "gateway-live", "gateway-paper"],
)
def test_documented_ports_are_honoured(port_text: str, expected: int) -> None:
    """The ports the README names must actually reach the connection."""
    _, port, _ = get_ibkr_connection_settings(env={"IBKR_PORT": port_text})
    assert port == expected


def test_host_and_client_id_are_read() -> None:
    host, port, client_id = get_ibkr_connection_settings(
        env={"IBKR_HOST": "192.168.1.50", "IBKR_PORT": "7497", "IBKR_CLIENT_ID": "42"}
    )
    assert (host, port, client_id) == ("192.168.1.50", 7497, 42)


def test_blank_and_whitespace_values_fall_back_to_defaults() -> None:
    host, port, client_id = get_ibkr_connection_settings(
        env={"IBKR_HOST": "   ", "IBKR_PORT": "", "IBKR_CLIENT_ID": "  "}
    )
    assert (host, port, client_id) == ("127.0.0.1", 4001, None)


@pytest.mark.parametrize("bad", ["7497x", "abc", "74 97", "0", "70000", "-1"])
def test_malformed_port_raises_instead_of_silently_using_the_default(bad: str) -> None:
    """A typo must not connect to a different gateway and report success.

    Falling back to 4001 on a bad IBKR_PORT is the same class of defect as
    booting degraded: the operator believes they configured something.
    """
    with pytest.raises(IBKRSettingsError) as caught:
        get_ibkr_connection_settings(env={"IBKR_PORT": bad})
    assert "IBKR_PORT" in str(caught.value)


def test_malformed_client_id_raises() -> None:
    with pytest.raises(IBKRSettingsError):
        get_ibkr_connection_settings(env={"IBKR_CLIENT_ID": "not-a-number"})


def test_app_passes_the_resolved_settings_to_realtimeib() -> None:
    """The connection target must come from the resolver, not a literal.

    This is the defect both beads describe. Asserting on app.py's text is
    normally the wrong move (AGENTS.md rule 3), but app.py builds RealTimeIB at
    import time against a live gateway, so it cannot be imported in a test. The
    assertion is therefore narrow: the hardcoded literal must be gone and the
    resolver must be used.
    """
    source = (REPO_ROOT / "Live" / "app.py").read_text(encoding="utf-8")
    assert 'RealTimeIB(host="127.0.0.1", port=4001)' not in source, (
        "app.py still hardcodes the IBKR connection target"
    )
    assert "get_ibkr_connection_settings()" in source
    assert "client_id=ibkr_client_id" in source, "client_id is still not passed through"


def test_settings_panel_shows_the_effective_values_not_its_own_defaults() -> None:
    """The panel must resolve through the same function the app uses."""
    settings_ui = (REPO_ROOT / "Live" / "ui" / "settings_ui.py").read_text(encoding="utf-8")
    assert "get_ibkr_connection_settings()" in settings_ui, (
        "settings_ui must show effective settings, or it can drift from the app"
    )
    assert '_env("IBKR_PORT", "4001")' in settings_ui, (
        "the diagnostic fallback for a malformed port should remain"
    )


def test_settings_panel_renders_with_a_malformed_port(monkeypatch) -> None:
    """Settings is where you diagnose a bad port, so it must not fail to load."""
    import sys

    sys.path.insert(0, str(REPO_ROOT / "Live"))
    from ui.settings_ui import build_settings_tab

    monkeypatch.setenv("IBKR_PORT", "74nine7")
    layout = build_settings_tab()
    assert layout is not None
    rendered = str(layout)
    assert "IBKR settings error" in rendered, "the panel hid a malformed port"
    assert "IBKR_PORT" in rendered
