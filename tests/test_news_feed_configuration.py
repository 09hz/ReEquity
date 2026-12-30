"""Per-feed configuration (bd ReEquity-liz.3). Offline: the transport is faked."""
from __future__ import annotations

import inspect
import json

import pytest

from fake_http import FakeResponse, install_fake_session
from services.research import news_feeds
from services.research.news_feeds import (
    DEFAULT_ITEMS_PER_FEED,
    FEEDS_ENV_VAR,
    FeedConfigError,
    configured_feeds,
    fetch_default_news,
    fetch_rss_feed,
)
from services.research.sources import get

FED = "https://www.federalreserve.gov/feeds/press_all.xml"
SEC = "https://www.sec.gov/news/pressreleases.rss"
BLS = "https://www.bls.gov/feed/bls_latest.rss"
BEA = "https://apps.bea.gov/rss/rss.xml"
MINE = "https://mine.example/rss"

RSS = (
    "<rss><channel>"
    + "".join(f"<item><title>Headline {n}</title></item>" for n in range(8))
    + "</channel></rss>"
)


@pytest.fixture(autouse=True)
def clean_state(monkeypatch):
    monkeypatch.delenv(FEEDS_ENV_VAR, raising=False)
    monkeypatch.setattr(news_feeds, "_last_polls", {})


@pytest.fixture
def transport(monkeypatch):
    return install_fake_session(monkeypatch, lambda url: FakeResponse(RSS))


def configure(monkeypatch, *entries):
    monkeypatch.setenv(FEEDS_ENV_VAR, json.dumps(list(entries)))


def requested(calls):
    return [call["url"] for call in calls]


def mine(**overrides):
    return {"key": "mine", "source": "My Feed", "url": MINE, "publisher": "news", **overrides}


@pytest.fixture(autouse=True)
def _sec_contact_is_configured(sec_contact_configured):
    """These fakes answer sec.gov, and SEC requests need a contact email.

    bd ReEquity-6ib: without one the app refuses to send the request at all,
    so the module runs as a configured install. The unconfigured case has its
    own tests in tests/test_sec_requests_carry_a_contact.py.
    """


class Clock:
    now = 1000.0

    def __call__(self):
        return self.now


def test_without_user_config_the_built_ins_are_unchanged(transport):
    # Deliberately an explicit snapshot, not derived from configured_feeds():
    # this is the one assertion that says WHICH feeds ship, so deriving it from
    # the registry would make it vacuous. Updated for bd ReEquity-liz.4, which
    # added the BEA news feed (verified live: 200, 52 items) as part of
    # replacing the Google News aggregator route with publisher feeds.
    feeds = {f["key"]: (f["source"], f["url"], f["enabled"]) for f in configured_feeds()}
    assert feeds == {
        "federal_reserve_press": ("Federal Reserve Press Releases", FED, True),
        "sec_press": ("SEC Press Releases", SEC, True),
        "bls_latest": ("BLS Latest Numbers", BLS, True),
        "bea_news": ("BEA News Releases", BEA, True),
    }
    assert fetch_default_news().ok
    assert sorted(requested(transport)) == sorted([FED, SEC, BLS, BEA])


def test_each_built_in_hangs_off_its_publishers_descriptor():
    for feed in configured_feeds():
        publisher = get(feed["publisher"])
        assert feed["key"] in [spec.key for spec in publisher.feeds]
        assert feed["category"] == publisher.category


def test_a_user_adds_a_feed_without_editing_python(monkeypatch, transport):
    configure(monkeypatch, mine())
    result = fetch_default_news()
    assert MINE in requested(transport)
    assert "My Feed" in {item.source for item in result.items}


@pytest.mark.parametrize("entry, url", [
    (mine(enabled=False), MINE),
    ({"key": "sec_press", "enabled": False}, SEC),
])
def test_a_disabled_feed_is_never_fetched(monkeypatch, transport, entry, url):
    configure(monkeypatch, entry)
    fetch_default_news()
    assert transport
    assert url not in requested(transport)


def test_a_poll_interval_is_honoured(monkeypatch, transport):
    configure(monkeypatch, mine(poll_minutes=60))
    clock = Clock()
    first = fetch_default_news(clock=clock)
    clock.now += 3599
    second = fetch_default_news(clock=clock)

    assert requested(transport).count(MINE) == 1
    assert requested(transport).count(SEC) == 2  # no interval: every refresh
    assert second.items == first.items  # not due is not the same as empty

    clock.now += 1
    fetch_default_news(clock=clock)
    assert requested(transport).count(MINE) == 2


def test_a_later_caller_may_ask_for_more_than_the_first(monkeypatch, transport):
    configure(monkeypatch, mine(poll_minutes=60))
    mine_items = lambda result: [i for i in result.items if i.source == "My Feed"]
    assert len(mine_items(fetch_default_news(per_feed=1))) == 1
    assert len(mine_items(fetch_default_news(per_feed=6))) == 6


def test_a_failing_feed_stays_reported_as_failing_until_it_is_due(monkeypatch):
    calls = install_fake_session(
        monkeypatch,
        lambda url: FakeResponse(RSS, status=404 if url == MINE else 200),
    )
    configure(monkeypatch, mine(poll_minutes=60))
    clock = Clock()
    first = fetch_default_news(clock=clock)
    second = fetch_default_news(clock=clock)

    assert [e.source for e in first.errors] == ["My Feed"]
    assert second.errors == first.errors
    assert requested(calls).count(MINE) == 1


@pytest.mark.parametrize("raw, message", [
    ("[", "not valid JSON"),
    ('{"key": "mine"}', "JSON list"),
    ('["mine"]', "JSON object"),
    (json.dumps([{"url": MINE}]), 'needs a "key"'),
    (json.dumps([{"key": "mine", "url": MINE}]), "missing"),
    (json.dumps([mine(publisher="nobody")]), "unknown publisher"),
    (json.dumps([mine(url="mine.example")]), "http://"),
    (json.dumps([mine(enabled="false")]), "true or false"),
    (json.dumps([mine(poll_minutes="60")]), "poll_minutes"),
    (json.dumps([mine(poll_minutes=-1)]), "poll_minutes"),
    (json.dumps([mine(interval=60)]), "unknown field"),
    (json.dumps([mine(), mine()]), "duplicate"),
])
def test_a_malformed_config_fails_loudly(monkeypatch, transport, raw, message):
    monkeypatch.setenv(FEEDS_ENV_VAR, raw)
    with pytest.raises(FeedConfigError) as caught:
        fetch_default_news()
    assert FEEDS_ENV_VAR in str(caught.value)
    assert message in str(caught.value)
    assert transport == []


def test_both_call_sites_share_one_item_count(transport):
    # The invariant is the per-feed CAP applying identically at both call sites,
    # not how many feeds ship -- so the feed count is derived while the cap
    # stays a literal. Before bd ReEquity-liz.4 this read "== 9" (3 feeds x 3),
    # which made every new publisher feed look like a regression.
    for function in (fetch_rss_feed, fetch_default_news):
        default = inspect.signature(function).parameters["per_feed"].default
        assert default == DEFAULT_ITEMS_PER_FEED == 3
    enabled = [feed for feed in configured_feeds() if feed["enabled"]]
    assert len(enabled) >= 4, "the catalog lost its publisher feeds"
    assert len(fetch_rss_feed(MINE)) == 3
    assert len(fetch_default_news().items) == DEFAULT_ITEMS_PER_FEED * len(enabled)


def test_feed_fetches_are_revalidated_by_the_shared_client(monkeypatch):
    seen: set[str] = set()

    def respond(url):
        if url in seen:
            return FakeResponse(b"", status=304)
        seen.add(url)
        return FakeResponse(RSS, headers={"ETag": '"v1"'})

    calls = install_fake_session(monkeypatch, respond)
    first = fetch_default_news()
    second = fetch_default_news()

    # The invariant is "no If-None-Match on the first pass, the stored ETag on
    # the second", for however many feeds ship -- the feed count is incidental.
    # Before bd ReEquity-liz.4 this hard-coded [None] * 3 + ['"v1"'] * 3.
    feed_count = len([feed for feed in configured_feeds() if feed["enabled"]])
    assert feed_count >= 4, "the catalog lost its publisher feeds"
    assert [c["headers"].get("If-None-Match") for c in calls] == (
        [None] * feed_count + ['"v1"'] * feed_count
    )
    assert second.ok
    assert second.items == first.items
