"""SEC gets a contact email, or the request is not sent at all (bd ReEquity-6ib).

A live Suggest Symbols click sent SEC the URL-only identity
(``ReEquity/1.0 (+https://github.com/09hz/ReEquity)``) and SEC answered HTTP
403: its fair-access policy wants a contact ADDRESS, in the form
``Name email@domain``. The owner's decision is that SEC requests carry the
contact email the setup panel saves (bd ReEquity-bhp, ``REEQUITY_USER_AGENT``),
and that with no contact configured the app says so instead of sending a
request it knows will be refused.

Everything here is offline: the shared client's session is faked, and the
peer index is given a cache under ``tmp_path``.

What these tests hold in place:

* one builder, in ``http_identity``, produces the SEC User-Agent;
* every SEC caller -- newsroom adapter, companyfacts parser, SIC peer index --
  and the shared client itself send it;
* the other sources keep the URL-only identity the owner chose for them;
* with no contact, callers fail with a message naming the screen that fixes it,
  nothing is sent, and the Symbol Explorer still falls back to its catalog.
"""

from __future__ import annotations

import json

import pytest

from fake_http import FakeResponse, install_fake_session
from services.ai.auto_lab_orchestrator.symbol_discovery import (
    PEER_MAP,
    SOURCE_CATALOG,
    discover_symbol_universe,
)
from services.net import http_client
from services.research.http_identity import (
    DEFAULT_USER_AGENT,
    SEC_CONTACT_MISSING_MESSAGE,
    SecContactMissing,
    is_sec_url,
    research_headers,
    research_user_agent,
    sec_contact_email,
    sec_headers,
    sec_user_agent,
)
from services.research.peers import PeerResolver, SecSicPeerIndex
from services.research.peers.sec_sic import SEC_TICKERS_URL, RateLimiter, SecUnavailable

CONTACT = "research@example.invalid"
EXPECTED_SEC_AGENT = f"ReEquity {CONTACT}"
SEC_JSON_URL = "https://data.sec.gov/api/xbrl/companyfacts/CIK0000320193.json"


@pytest.fixture
def no_contact(monkeypatch):
    """A stock install: nothing configured, so SEC must not be called."""
    monkeypatch.delenv("REEQUITY_USER_AGENT", raising=False)
    monkeypatch.delenv("SEC_USER_AGENT", raising=False)


@pytest.fixture
def contact(monkeypatch):
    """The setup panel's own shape: the bot form wrapping the address."""
    monkeypatch.delenv("SEC_USER_AGENT", raising=False)
    monkeypatch.setenv("REEQUITY_USER_AGENT", f"ReEquity/1.0 ({CONTACT})")
    return CONTACT


class TestTheSecUserAgent:
    def test_it_is_built_from_the_configured_contact(self, contact):
        assert sec_user_agent() == EXPECTED_SEC_AGENT
        assert sec_contact_email() == CONTACT

    def test_a_bare_address_is_enough(self, monkeypatch):
        monkeypatch.delenv("SEC_USER_AGENT", raising=False)
        monkeypatch.setenv("REEQUITY_USER_AGENT", CONTACT)
        assert sec_user_agent() == EXPECTED_SEC_AGENT

    def test_a_whole_user_agent_in_secs_own_form_is_sent_verbatim(self, monkeypatch):
        """An explicit override wins: the owner may declare any name."""
        monkeypatch.delenv("SEC_USER_AGENT", raising=False)
        monkeypatch.setenv("REEQUITY_USER_AGENT", f"Acme Research {CONTACT}")
        assert sec_user_agent() == f"Acme Research {CONTACT}"

    def test_the_legacy_sec_variable_is_honoured(self, monkeypatch):
        monkeypatch.delenv("REEQUITY_USER_AGENT", raising=False)
        monkeypatch.setenv("SEC_USER_AGENT", f"Acme Research {CONTACT}")
        assert sec_user_agent() == f"Acme Research {CONTACT}"

    def test_it_follows_secs_name_then_address_format(self, contact):
        name, _, address = sec_user_agent().partition(" ")
        assert name == "ReEquity"
        assert "@" in address and "(" not in address

    def test_without_a_contact_it_refuses_and_names_the_screen(self, no_contact):
        assert sec_contact_email() == ""
        with pytest.raises(SecContactMissing) as refusal:
            sec_user_agent()
        message = str(refusal.value)
        assert message == SEC_CONTACT_MISSING_MESSAGE
        assert "contact email" in message and "Settings" in message

        with pytest.raises(SecContactMissing):
            sec_headers()

    def test_the_headers_declare_the_contact_and_accept_json(self, contact):
        headers = sec_headers()
        assert headers["User-Agent"] == EXPECTED_SEC_AGENT
        assert headers["Accept"] == "application/json"

    def test_the_other_sources_keep_the_url_only_identity(self, no_contact):
        # The owner's earlier decision (bd ReEquity-c9v) stands everywhere but
        # SEC: no personal address is published to BLS, FRED or a publisher.
        assert research_user_agent() == DEFAULT_USER_AGENT
        assert "@" not in research_headers()["User-Agent"]

    @pytest.mark.parametrize(
        "url, expected",
        [
            ("https://www.sec.gov/files/company_tickers.json", True),
            ("https://data.sec.gov/submissions/CIK0000320193.json", True),
            ("https://sec.gov/", True),
            ("https://api.stlouisfed.org/fred/series", False),
            # Not SEC: the suffix must be a label boundary, not a substring.
            ("https://sec.gov.example.test/files", False),
            ("https://notsec.gov/files", False),
        ],
    )
    def test_which_hosts_count_as_sec(self, url, expected):
        assert is_sec_url(url) is expected


class TestTheSharedClientEnforcesIt:
    """The backstop: a caller that forgets sec_headers() still complies."""

    def test_a_sec_request_leaves_with_the_contact(self, contact, monkeypatch):
        calls = install_fake_session(monkeypatch, lambda url: FakeResponse("{}"))
        http_client.get(SEC_JSON_URL, headers={"Accept": "application/json"}, cache=False)
        assert calls[0]["headers"]["User-Agent"] == EXPECTED_SEC_AGENT

    def test_a_sec_request_asking_only_for_research_headers_is_upgraded(self, contact, monkeypatch):
        # The SEC press feed goes through the news fetcher, which knows nothing
        # about SEC and asks for the generic identity.
        calls = install_fake_session(monkeypatch, lambda url: FakeResponse("{}"))
        http_client.get(
            "https://www.sec.gov/news/pressreleases.rss",
            headers=research_headers(accept="application/rss+xml"),
            cache=False,
        )
        assert calls[0]["headers"]["User-Agent"] == EXPECTED_SEC_AGENT

    def test_a_non_sec_request_keeps_the_generic_identity(self, contact, monkeypatch):
        calls = install_fake_session(monkeypatch, lambda url: FakeResponse("{}"))
        http_client.get("https://api.stlouisfed.org/fred/series", cache=False)
        assert calls[0]["headers"]["User-Agent"] == research_user_agent()
        assert calls[0]["headers"]["User-Agent"] != EXPECTED_SEC_AGENT

    def test_a_callers_own_user_agent_is_left_alone(self, contact, monkeypatch):
        calls = install_fake_session(monkeypatch, lambda url: FakeResponse("{}"))
        http_client.get(SEC_JSON_URL, headers={"User-Agent": "Acme/2.0 ops@acme.test"}, cache=False)
        assert calls[0]["headers"]["User-Agent"] == "Acme/2.0 ops@acme.test"

    def test_without_a_contact_nothing_is_sent_to_sec(self, no_contact, monkeypatch):
        calls = install_fake_session(monkeypatch, lambda url: FakeResponse("{}"))
        with pytest.raises(SecContactMissing):
            http_client.get(SEC_JSON_URL, cache=False)
        assert calls == [], "a request SEC will refuse must not be sent at all"


class TestEverySecCallerSendsIt:
    def test_the_newsroom_adapter_sends_the_contact(self, contact, monkeypatch):
        from services.research import sec_newsroom_adapter as adapter

        monkeypatch.setitem(adapter._SEC_TICKER_MAP_CACHE, "data", {})
        monkeypatch.setitem(adapter._SEC_TICKER_MAP_CACHE, "loaded_at", 0.0)
        calls = install_fake_session(
            monkeypatch,
            lambda url: FakeResponse(
                json.dumps({"0": {"cik_str": 320193, "ticker": "AAPL", "title": "Apple Inc."}})
            ),
        )
        assert "AAPL" in adapter._ticker_map()
        assert calls[0]["headers"]["User-Agent"] == EXPECTED_SEC_AGENT

    def test_the_companyfacts_parser_sends_the_contact(self, contact, monkeypatch):
        from services.research import sec_companyfacts_parser as parser

        calls = install_fake_session(
            monkeypatch,
            lambda url: FakeResponse(
                json.dumps({"0": {"cik_str": 320193, "ticker": "AAPL", "title": "Apple Inc."}})
            ),
        )
        assert parser.resolve_ticker_to_cik("AAPL")[0] == "0000320193"
        assert calls[0]["headers"]["User-Agent"] == EXPECTED_SEC_AGENT

    def test_the_sic_peer_index_sends_the_contact(self, contact, monkeypatch, tmp_path):
        calls = install_fake_session(monkeypatch, lambda url: FakeResponse("{}"))
        index = SecSicPeerIndex(
            tmp_path / "cache.json", rate_limiter=RateLimiter(0.0, sleep=lambda _s: None)
        )
        with pytest.raises(SecUnavailable):  # an empty ticker file, not a header fault
            index.ticker_rows()
        assert calls[0]["url"] == SEC_TICKERS_URL
        assert calls[0]["headers"]["User-Agent"] == EXPECTED_SEC_AGENT

    @pytest.mark.parametrize(
        "module",
        [
            "services/research/sec_newsroom_adapter.py",
            "services/research/sec_companyfacts_parser.py",
            "services/research/peers/sec_sic.py",
        ],
    )
    def test_no_sec_module_builds_its_request_with_the_generic_headers(self, module, live_root):
        """The client is a backstop, not the design.

        A module that asks for research_headers() sends a request SEC refuses
        and only finds out from the client; sec_headers() refuses first, which
        is what lets the caller report a reason. One builder, one import
        (AGENTS.md rule 6).
        """
        text = (live_root / module).read_text(encoding="utf-8")
        assert "sec_headers" in text, f"{module} must use the shared SEC headers"
        assert "research_headers" not in text, (
            f"{module} talks to sec.gov, which refuses the generic identity; "
            "import sec_headers from services.research.http_identity"
        )


class TestWithoutAContactTheUserIsTold:
    def _index(self, tmp_path) -> SecSicPeerIndex:
        return SecSicPeerIndex(
            tmp_path / "cache.json", rate_limiter=RateLimiter(0.0, sleep=lambda _s: None)
        )

    def test_the_peer_index_reports_the_instruction_not_an_exception_class(
        self, no_contact, monkeypatch, tmp_path
    ):
        calls = install_fake_session(monkeypatch, lambda url: FakeResponse("{}"))
        with pytest.raises(SecUnavailable) as refusal:
            self._index(tmp_path).industry("AMD")
        assert str(refusal.value) == SEC_CONTACT_MISSING_MESSAGE
        assert calls == []

    def test_the_symbol_explorer_says_why_and_falls_back_to_its_catalog(
        self, no_contact, monkeypatch, tmp_path
    ):
        install_fake_session(monkeypatch, lambda url: FakeResponse("{}"))
        resolver = PeerResolver(self._index(tmp_path))

        lookup = resolver.peers("AMD", 10)
        assert lookup.note == f"SEC EDGAR unavailable: {SEC_CONTACT_MISSING_MESSAGE}"

        packet = discover_symbol_universe("AMD", None, 20, resolver=resolver)
        rows = {row["symbol"] for row in packet["ranked_candidates"]}
        catalog_peers = {peer for peer, _ in PEER_MAP["AMD"]}
        assert catalog_peers & rows, "the curated catalog is still the fallback"
        assert packet["peer_sources"][0]["source"] == SOURCE_CATALOG
        assert SEC_CONTACT_MISSING_MESSAGE in packet["peer_sources"][0]["note"]

    def test_the_newsroom_writes_a_card_naming_the_fix(self, no_contact, monkeypatch):
        from services.research import sec_newsroom_adapter as adapter

        monkeypatch.setitem(adapter._SEC_TICKER_MAP_CACHE, "data", {})
        monkeypatch.setitem(adapter._SEC_TICKER_MAP_CACHE, "loaded_at", 0.0)
        calls = install_fake_session(monkeypatch, lambda url: FakeResponse("{}"))

        results = adapter.extend_results_with_sec_companyfacts("AAPL earnings", ["sec"], [])

        assert calls == []
        summaries = " ".join(str(row.get("summary", "")) for row in results)
        assert SEC_CONTACT_MISSING_MESSAGE in summaries
