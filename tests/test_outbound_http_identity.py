"""Outbound HTTP identity is shared, branded, and carries a real contact.

bd ReEquity-zna.5 (dead brand leaking to third parties) and bd ReEquity-c9v
(placeholder contact sent to SEC/BLS/RSS).

These tests scan the tree rather than checking one module, because the defect
was never a wrong string in a known place -- it was ten literals in eight files
with no shared builder, so each new data source invented its own. A unit test on
http_identity would have passed throughout. The scan is the guard.
"""
from __future__ import annotations

import re
import sys
from pathlib import Path

import pytest
from fake_http import FakeResponse, install_fake_session

REPO_ROOT = Path(__file__).resolve().parents[1]
LIVE_ROOT = REPO_ROOT / "Live"

if str(LIVE_ROOT) not in sys.path:
    sys.path.insert(0, str(LIVE_ROOT))

from services.research.http_identity import (  # noqa: E402
    DEFAULT_USER_AGENT,
    PROJECT_URL,
    research_headers,
    research_user_agent,
)
from services.research.series.transport import read_url  # noqa: E402

#: The module that is allowed to contain identity string literals.
IDENTITY_MODULE = LIVE_ROOT / "services" / "research" / "http_identity.py"


def _python_sources() -> list[Path]:
    return [
        p
        for p in LIVE_ROOT.rglob("*.py")
        if p != IDENTITY_MODULE and "__pycache__" not in p.parts
    ]


class TestTheIdentityItself:
    def test_it_names_the_current_product(self):
        assert DEFAULT_USER_AGENT.startswith("ReEquity/"), DEFAULT_USER_AGENT

    def test_it_carries_a_contactable_url_and_no_email(self):
        # The owner's decision: a project URL is contactable and stable, and
        # does not publish a personal address in a public repo.
        assert PROJECT_URL in DEFAULT_USER_AGENT
        assert PROJECT_URL.startswith("https://")
        assert "@" not in DEFAULT_USER_AGENT, (
            f"no email address in the User-Agent: {DEFAULT_USER_AGENT}"
        )

    def test_it_does_not_claim_to_be_a_browser(self):
        lowered = DEFAULT_USER_AGENT.lower()
        for spoof in ("mozilla", "chrome", "safari", "applewebkit"):
            assert spoof not in lowered, (
                f"{spoof!r} misrepresents automated traffic as a browser"
            )

    def test_the_environment_override_is_read_at_call_time(self, monkeypatch):
        """The original bug: the header dict was built at module import.

        sec_newsroom_adapter did ``SEC_HEADERS = {...}`` at import, so setting
        SEC_USER_AGENT later changed nothing and the placeholder was sent.
        """
        monkeypatch.setenv("REEQUITY_USER_AGENT", "Custom/9.9 (+https://example.org)")
        assert research_user_agent() == "Custom/9.9 (+https://example.org)"
        assert research_headers()["User-Agent"] == "Custom/9.9 (+https://example.org)"

    def test_the_legacy_env_var_still_works(self, monkeypatch):
        # README documents SEC_USER_AGENT; dropping support would silently
        # revert a value someone had already configured.
        monkeypatch.delenv("REEQUITY_USER_AGENT", raising=False)
        monkeypatch.setenv("SEC_USER_AGENT", "Legacy/1.0 (+https://example.org)")
        assert research_user_agent() == "Legacy/1.0 (+https://example.org)"

    def test_blank_env_does_not_erase_the_identity(self, monkeypatch):
        monkeypatch.setenv("REEQUITY_USER_AGENT", "   ")
        monkeypatch.delenv("SEC_USER_AGENT", raising=False)
        assert research_user_agent() == DEFAULT_USER_AGENT

    def test_headers_always_include_the_identity(self):
        # Callers pass accept=, never a bare dict, so a new call site cannot
        # forget the User-Agent -- which is how BLS sent python-requests.
        headers = research_headers(accept="text/csv,*/*")
        assert headers["User-Agent"] == research_user_agent()
        assert headers["Accept"] == "text/csv,*/*"

    def test_extra_headers_do_not_displace_the_identity(self):
        headers = research_headers(**{"Content-Type": "application/json"})
        assert headers["Content-Type"] == "application/json"
        assert headers["User-Agent"] == research_user_agent()


class TestNoPlaceholderContactSurvives:
    @pytest.mark.parametrize(
        "placeholder",
        ["contact@example.com", "local@example.com", "contact=local"],
    )
    def test_the_placeholder_contacts_are_gone(self, placeholder):
        """These were really sent to sec.gov, bls.gov and publisher RSS feeds.

        example.com is reserved by RFC 2606 and nobody reads mail there, so the
        contact a source operator would have used was guaranteed to be a dead
        end.
        """
        hits = [
            f"{p.relative_to(REPO_ROOT)}"
            for p in _python_sources()
            if placeholder in p.read_text(encoding="utf-8", errors="replace")
        ]
        assert not hits, (
            f"{placeholder!r} is a placeholder contact and must not be sent to "
            f"a third party; found in {hits}. Use research_headers() from "
            "services.research.http_identity."
        )


class TestNoDeadBrandInOutboundHeaders:
    #: Matches a User-Agent value in a dict literal, a kwarg default, or an
    #: os.getenv default -- the three shapes the ten original literals used.
    UA_LITERAL = re.compile(
        r"""(?:["']User-Agent["']\s*:\s*|user_agent\s*[:=]\s*)["']([^"']{4,})["']""",
        re.IGNORECASE,
    )

    def test_no_user_agent_literal_outside_the_identity_module(self):
        """One concept, one implementation (AGENTS.md rule 6).

        Ten literals in six different spellings is precisely why changing the
        contact string was a multi-file archaeology exercise instead of a
        one-line edit.
        """
        offenders: list[str] = []
        for path in _python_sources():
            text = path.read_text(encoding="utf-8", errors="replace")
            for match in self.UA_LITERAL.finditer(text):
                value = match.group(1)
                line = text[: match.start()].count("\n") + 1
                offenders.append(f"{path.relative_to(REPO_ROOT)}:{line} -> {value!r}")
        assert not offenders, (
            "hard-coded User-Agent literals found; call research_headers() or "
            "research_user_agent() from services.research.http_identity "
            "instead:\n  " + "\n  ".join(offenders)
        )

    @pytest.mark.parametrize("dead_brand", ["AlgoTrader", "algotrader"])
    def test_the_retired_brand_is_not_announced_to_third_parties(self, dead_brand):
        """Scoped to outbound identity, not the whole repo.

        ALGOTRADER_* env vars are a separate, deliberately staged rename (bd
        ReEquity-zna.9) with a deprecation window, so this must not fail on
        them. What it checks is narrower: that the name is not inside a string
        this process sends to sec.gov, bls.gov or the Fed.
        """
        offenders: list[str] = []
        for path in _python_sources():
            text = path.read_text(encoding="utf-8", errors="replace")
            for match in self.UA_LITERAL.finditer(text):
                if dead_brand in match.group(1):
                    line = text[: match.start()].count("\n") + 1
                    offenders.append(f"{path.relative_to(REPO_ROOT)}:{line}")
        assert not offenders, (
            f"the retired name {dead_brand!r} is being sent in a User-Agent "
            f"at {offenders}"
        )


class TestEveryOutboundResearchCallIsIdentified:
    def test_bare_urlopen_on_a_string_url_is_not_used_for_research_apis(self):
        """``urlopen("http://...")`` cannot carry a header.

        Two FRED call sites did this and sent Python-urllib with no contact.
        A Request object is required, which is what makes the identity
        attachable at all.
        """
        pattern = re.compile(r"urlopen\(\s*[\"']https?://")
        offenders = []
        for path in _python_sources():
            text = path.read_text(encoding="utf-8", errors="replace")
            for match in pattern.finditer(text):
                line = text[: match.start()].count("\n") + 1
                offenders.append(f"{path.relative_to(REPO_ROOT)}:{line}")
        assert not offenders, (
            "urlopen() on a literal URL sends no User-Agent; wrap it in "
            f"Request(url, headers=research_headers()): {offenders}"
        )

    def test_the_sec_adapter_builds_its_headers_lazily(self):
        """A module-level SEC_HEADERS constant is the import-time bug itself."""
        text = (
            LIVE_ROOT / "services" / "research" / "sec_newsroom_adapter.py"
        ).read_text(encoding="utf-8")
        assert not re.search(r"^SEC_HEADERS\s*=", text, re.MULTILINE), (
            "SEC_HEADERS as a module constant freezes the User-Agent at import "
            "time, so an environment override set afterwards is ignored. Keep "
            "sec_headers() a function."
        )

    def test_the_bls_request_is_identified(self, monkeypatch):
        """BLS got python-requests/x.y with no contact at all.

        DELIBERATE CHANGE, bd ReEquity-liz.11 slice B. This used to assert that
        ``bls_newsroom_adapter.py`` contained ``research_headers(``. That module
        no longer sends anything: its ``requests.post`` to api.bls.gov was
        folded into ``series/bls_series.py``, which fetches through
        ``series/transport.py``. So the assertion follows the request to where
        it now lives instead of passing on a file that makes none -- the
        original would have gone green on an adapter that imported
        ``research_headers`` and never called it.

        Both halves are asserted: the adapter must NOT build a request, and the
        request the series layer sends must identify itself.
        """
        adapter = (
            LIVE_ROOT / "services" / "research" / "bls_newsroom_adapter.py"
        ).read_text(encoding="utf-8")
        assert "requests.post(" not in adapter and "urlopen(" not in adapter, (
            "the BLS adapter fetches again; BLS has one fetch path, "
            "services.research.series.bls_series"
        )

        calls = install_fake_session(
            monkeypatch, lambda url: FakeResponse('{"status": "REQUEST_SUCCEEDED"}')
        )
        read_url("https://api.bls.gov/probe", accept="application/json", data=b"{}")
        assert calls[0]["headers"]["User-Agent"] == research_user_agent(), (
            "the BLS API call must declare an identity like every other source"
        )
        assert calls[0]["headers"]["Accept"] == "application/json"
