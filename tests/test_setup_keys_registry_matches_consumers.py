"""Every setup key is the exact variable its consumer reads (bd ReEquity-bhp).

Proven by setting the variable and asking the consumer, so a rename on either
side fails here instead of leaving a field that saves into nothing.
"""

from __future__ import annotations

import re

import pytest
from setup_keys_support import isolate

from services.setup_keys.registry import GROUPS, KEYS_BY_NAME, SETUP_KEYS


@pytest.fixture(autouse=True)
def clean(monkeypatch, tmp_path):
    isolate(monkeypatch, tmp_path)


def test_fred_key(monkeypatch):
    from services.research.fred_connector import get_fred_api_key

    monkeypatch.setenv("FRED_API_KEY", "fred-123")
    assert get_fred_api_key() == "fred-123"


def test_contact_user_agent(monkeypatch):
    from services.research.http_identity import research_user_agent

    monkeypatch.setenv("REEQUITY_USER_AGENT", "ReEquity/1.0 (me@example.org)")
    assert research_user_agent() == "ReEquity/1.0 (me@example.org)"


def test_llm_keys(monkeypatch):
    from services.llm.provider_factory import build_llm_provider

    monkeypatch.setenv("LLM_PROVIDER", "openai")
    monkeypatch.setenv("LLM_API_KEY", "llm-secret")
    monkeypatch.setenv("LLM_MODEL", "model-x")
    monkeypatch.setenv("LLM_BASE_URL", "http://127.0.0.1:9/v1")
    provider = build_llm_provider(enforce_policy=False)
    assert (provider.api_key, provider.model, provider.base_url) == (
        "llm-secret",
        "model-x",
        "http://127.0.0.1:9/v1",
    )
    assert KEYS_BY_NAME["LLM_PROVIDER"].choices, "provider is a fixed choice"
    for choice in KEYS_BY_NAME["LLM_PROVIDER"].choices:
        monkeypatch.setenv("LLM_PROVIDER", choice)
        reason = getattr(build_llm_provider(enforce_policy=False), "reason", "")
        assert "Unsupported" not in str(reason), f"{choice} is not a provider the factory knows"


def test_openai_key_fallback_is_still_honoured(monkeypatch):
    from services.llm.provider_factory import build_llm_provider

    monkeypatch.setenv("LLM_PROVIDER", "openai")
    monkeypatch.setenv("OPENAI_API_KEY", "legacy")
    monkeypatch.setenv("LLM_MODEL", "model-x")
    assert build_llm_provider(enforce_policy=False).api_key == "legacy"


def test_ibkr_keys():
    from services.market_data.provider_factory import get_ibkr_connection_settings

    env = {"IBKR_HOST": "10.0.0.5", "IBKR_PORT": "4002", "IBKR_CLIENT_ID": "7"}
    assert get_ibkr_connection_settings(env) == ("10.0.0.5", 4002, 7)


def test_every_registry_key_has_a_consumer_test_above():
    """Renaming a key in the registry, or adding one, must come with proof
    that a consumer reads that exact name."""
    proven = {
        "FRED_API_KEY",
        "REEQUITY_USER_AGENT",
        "LLM_PROVIDER",
        "LLM_API_KEY",
        "LLM_MODEL",
        "LLM_BASE_URL",
        "IBKR_HOST",
        "IBKR_PORT",
        "IBKR_CLIENT_ID",
    }
    assert set(KEYS_BY_NAME) == proven


def test_only_the_ibkr_connection_needs_a_restart():
    assert {k.name for k in SETUP_KEYS if k.restart} == {"IBKR_HOST", "IBKR_PORT", "IBKR_CLIENT_ID"}


def test_secrets_are_exactly_the_api_keys():
    assert {k.name for k in SETUP_KEYS if k.secret} == {"FRED_API_KEY", "LLM_API_KEY"}


def test_no_broker_or_order_credentials():
    """Research tool, not a broker (AGENTS.md, bd ReEquity-8ez)."""
    forbidden = re.compile(r"TRADIER|ORDER|ACCOUNT|BROKER|PASSWORD|USERNAME", re.I)
    assert not [k.name for k in SETUP_KEYS if forbidden.search(k.name)]


def test_every_key_belongs_to_a_rendered_group():
    assert {k.group for k in SETUP_KEYS} <= set(GROUPS)
