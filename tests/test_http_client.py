"""The shared outbound HTTP client, and proof each caller uses it (bd ReEquity-liz.7).

Entirely offline: the fake replaces the ``requests.Session`` and the sleep is
injected, so nothing touches the network or waits.
"""
from __future__ import annotations

import json

import pytest
import requests
from requests.structures import CaseInsensitiveDict

from services.net import http_client
from services.research.http_identity import research_user_agent

URL = "https://example.test/data"


@pytest.fixture(autouse=True)
def _sec_contact_is_configured(sec_contact_configured):
    """These fakes answer sec.gov, and SEC requests need a contact email.

    bd ReEquity-6ib: without one the app refuses to send the request at all,
    so the module runs as a configured install. The unconfigured case has its
    own tests in tests/test_sec_requests_carry_a_contact.py.
    """


class FakeResponse:
    def __init__(self, status=200, content=b"{}", headers=None, url=URL):
        self.status_code = status
        self.content = content
        self.headers = CaseInsensitiveDict(headers or {})
        self.url = url

    def iter_content(self, chunk_size=1):
        yield self.content[:chunk_size]

    def close(self):
        pass


class FakeSession:
    """Replays scripted responses; the last one repeats."""

    def __init__(self, *script):
        self.script = list(script) or [FakeResponse()]
        self.calls = []

    def request(self, method, url, **kwargs):
        self.calls.append({"method": method, "url": url, **kwargs})
        item = self.script.pop(0) if len(self.script) > 1 else self.script[0]
        if isinstance(item, Exception):
            raise item
        return item


def make_client(*script):
    session = FakeSession(*script)
    sleeps: list[float] = []
    client = http_client.HttpClient(
        session=session, sleep=sleeps.append, jitter=lambda low, high: high
    )
    return client, session, sleeps


@pytest.fixture
def shared(monkeypatch):
    """Swap the app's client for a faked one; returns the installer."""

    def install(*script):
        client, session, _ = make_client(*script)
        monkeypatch.setattr(http_client, "default_client", client)
        return session

    return install


# --- retries ----------------------------------------------------------------

def test_429_is_retried_after_the_stated_delay():
    client, session, sleeps = make_client(
        FakeResponse(429, headers={"Retry-After": "7"}), FakeResponse(200, b"ok")
    )
    assert client.get(URL).content == b"ok"
    assert sleeps == [7.0]
    assert len(session.calls) == 2


def test_403_is_not_retried():
    client, session, sleeps = make_client(FakeResponse(403))
    with pytest.raises(http_client.StatusError) as caught:
        client.get(URL)
    assert caught.value.status == 403
    assert len(session.calls) == 1
    assert sleeps == []


def test_retries_are_bounded_and_distinct_from_a_404():
    client, session, sleeps = make_client(FakeResponse(503))
    with pytest.raises(http_client.RetriesExhausted) as caught:
        client.get(URL)
    assert (caught.value.status, caught.value.attempts) == (503, http_client.MAX_ATTEMPTS)
    assert len(session.calls) == http_client.MAX_ATTEMPTS
    assert sleeps == [0.5, 1.0]

    client, _, _ = make_client(FakeResponse(404))
    with pytest.raises(http_client.StatusError) as missing:
        client.get(URL)
    assert not isinstance(missing.value, http_client.RetriesExhausted)


def test_an_unreachable_network_is_its_own_failure():
    client, session, _ = make_client(requests.ConnectionError("no route"))
    with pytest.raises(http_client.NetworkError) as caught:
        client.get(URL)
    assert caught.value.status is None
    assert len(session.calls) == 1


def test_a_post_is_never_retried():
    client, session, _ = make_client(FakeResponse(503))
    with pytest.raises(http_client.StatusError):
        client.post(URL, data=b"x")
    assert len(session.calls) == 1


def test_a_retry_after_too_long_to_wait_gives_up_without_retrying_early():
    client, session, sleeps = make_client(FakeResponse(429, headers={"Retry-After": "3600"}))
    with pytest.raises(http_client.RetriesExhausted):
        client.get(URL)
    assert len(session.calls) == 1
    assert sleeps == []


def test_api_keys_do_not_reach_error_messages():
    client, _, _ = make_client(requests.ConnectionError("url: /x?api_key=SECRET"))
    with pytest.raises(http_client.NetworkError) as caught:
        client.get(URL, params={"api_key": "SECRET"})
    assert "SECRET" not in str(caught.value)
    assert "SECRET" not in caught.value.url


# --- conditional requests ---------------------------------------------------

def test_304_serves_the_cached_body_after_revalidating():
    validators = {"ETag": '"v1"', "Last-Modified": "Tue, 01 Dec 2026 00:00:00 GMT"}
    client, session, _ = make_client(
        FakeResponse(200, b"body", validators), FakeResponse(304, b"")
    )
    first = client.get(URL)
    second = client.get(URL)

    assert "If-None-Match" not in session.calls[0]["headers"]
    sent = session.calls[1]["headers"]
    assert sent["If-None-Match"] == '"v1"'
    assert sent["If-Modified-Since"] == validators["Last-Modified"]
    assert (first.from_cache, second.from_cache) == (False, True)
    assert second.content == b"body"
    assert second.status == 200


def test_without_validators_nothing_is_cached():
    client, session, _ = make_client(FakeResponse(200, b"body"))
    client.get(URL)
    client.get(URL)
    assert len(session.calls) == 2
    assert "If-None-Match" not in session.calls[1]["headers"]


# --- what every request carries ---------------------------------------------

@pytest.mark.parametrize("timeout", [None, 0, -1, "omitted", 3])
def test_every_request_has_a_timeout_and_the_identity(timeout):
    client, session, _ = make_client()
    kwargs = {} if timeout == "omitted" else {"timeout": timeout}
    client.get(URL, **kwargs)
    expected = 3 if timeout == 3 else http_client.DEFAULT_TIMEOUT_SECONDS
    assert session.calls[0]["timeout"] == expected
    assert session.calls[0]["headers"]["User-Agent"] == research_user_agent()


# --- every migrated caller goes through the shared client -------------------

def test_news_feeds_uses_the_shared_client(shared):
    from services.research.news_feeds import fetch_rss_feed

    rss = b"<rss><channel><item><title>Headline</title></item></channel></rss>"
    session = shared(FakeResponse(200, rss))
    assert [i.title for i in fetch_rss_feed(URL)] == ["Headline"]
    assert session.calls[0]["url"] == URL


def test_sec_newsroom_adapter_uses_the_shared_client(shared, monkeypatch):
    from services.research import sec_newsroom_adapter as adapter

    monkeypatch.setattr(adapter, "_SEC_TICKER_MAP_CACHE", {"loaded_at": 0.0, "data": {}})
    tickers = json.dumps({"0": {"ticker": "ABC", "cik_str": 1, "title": "Abc"}}).encode()
    session = shared(FakeResponse(200, tickers), FakeResponse(200, b'{"facts": {}}'))
    row, facts = adapter._companyfacts_for_ticker("ABC")
    assert (row["cik"], facts) == (1, {"facts": {}})
    assert len(session.calls) == 2


@pytest.mark.parametrize("module_name", ["sec_companyfacts_parser"])
def test_sec_json_helpers_use_the_shared_client(shared, module_name):
    import importlib

    module = importlib.import_module(f"services.research.{module_name}")
    session = shared(FakeResponse(200, b'{"a": 1}'))
    assert module._http_json(URL, user_agent="Test/1.0") == {"a": 1}
    assert session.calls[0]["headers"]["User-Agent"] == "Test/1.0"


def test_fred_connector_uses_the_shared_client(shared):
    from services.research import fred_connector

    session = shared(FakeResponse(200, b'{"seriess": [{"id": "UNRATE"}]}'))
    found = fred_connector.search_fred_series("jobs", api_key="k")
    assert found == [{"id": "UNRATE"}]
    assert "series/search" in session.calls[0]["url"]


def test_result_validator_uses_the_shared_client(shared):
    from services.research.result_validator import validate_research_url

    session = shared(FakeResponse(200, b"<html>fine</html>"))
    assert validate_research_url(URL, fetch=True).status == "ok"
    assert session.calls[0]["url"] == URL

    shared(FakeResponse(404))
    missing = validate_research_url(URL, fetch=True)
    assert (missing.status, missing.http_status) == ("failed", 404)

    shared(requests.ConnectionError("down"))
    unreachable = validate_research_url(URL, fetch=True)
    assert unreachable.http_status is None
    assert unreachable.message.startswith("URL error")


def test_llm_provider_uses_the_shared_client(shared):
    from services.llm.openai_compatible_provider import (
        LLMProviderHTTPError,
        OpenAICompatibleLLMProvider,
    )

    provider = OpenAICompatibleLLMProvider(base_url="http://llm.test/v1", model="m")
    session = shared(FakeResponse(200, b'{"choices": [{"message": {"content": "hi"}}]}'))
    assert provider.generate([{"role": "user", "content": "q"}]).content == "hi"
    assert session.calls[0]["method"] == "POST"
    assert session.calls[0]["timeout"] == provider.timeout

    shared(FakeResponse(400, b'{"error": {"message": "nope"}}'))
    with pytest.raises(LLMProviderHTTPError) as caught:
        provider.generate([{"role": "user", "content": "q"}])
    assert (caught.value.status_code, caught.value.error_message) == (400, "nope")
