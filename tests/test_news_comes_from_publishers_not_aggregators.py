"""News reaches the Newsroom through publishers, never through an aggregator.

bd ReEquity-liz.4. The catalog used to carry a "news" descriptor whose homepage
was news.google.com, whose link_builder emitted a Google News search and which
was ``selected_by_default=True`` -- so the one non-publisher source in an
otherwise primary/official design was ON for every research query. Google News
gives no stable publisher identity, so authority scoring could only ever report
AGGREGATOR for anything arriving that way; it could never report "this came from
the Federal Reserve".

What this file pins:
- every registered FeedSpec URL belongs to the publisher descriptor hosting it
- no link_builder, recommendation row or hygiene marker emits a Google News URL
- an item fetched from a registered feed reports the PUBLISHER's own tier
- an aggregator is never routed or preselected

Offline. The one fetching test fakes the transport with fake_http.
"""

from __future__ import annotations

from pathlib import Path
from urllib.parse import urlparse

import pytest

from fake_http import FakeResponse, install_fake_session
from services.research import news_feeds
from services.research.evidence_coverage import BUCKETS
from services.research.news_feeds import FEEDS_ENV_VAR, configured_feeds, fetch_default_news
from services.research.result_hygiene import (
    MANUAL_SEARCH_URL_MARKERS,
    is_manual_search_result,
)
from services.research.search_links import build_source_search_links
from services.research.sources import all_sources, get
from services.research.sources.descriptor import SourceAuthority


AGGREGATOR_HOSTS = ("news.google.com",)

LIVE_ROOT = Path(__file__).resolve().parents[1] / "Live"

#: Queries chosen to reach every branch of every link_builder, including the
#: news-flavoured wording that used to route to Google News.
QUERIES = (
    "latest economic news headlines today",
    "inflation outlook",
    "MSFT earnings guidance",
    "unemployment and payrolls",
    "federal debt and deficit",
    "global growth",
)

RSS = (
    "<rss><channel>"
    "<item><title>Publisher headline</title>"
    "<link>https://example.invalid/a</link>"
    "<pubDate>Tue, 23 Dec 2026 10:00:00 GMT</pubDate></item>"
    "</channel></rss>"
)


@pytest.fixture(autouse=True)
def clean_feed_state(monkeypatch):
    monkeypatch.delenv(FEEDS_ENV_VAR, raising=False)
    monkeypatch.setattr(news_feeds, "_last_polls", {})


def _registrable_domain(url: str) -> str:
    host = urlparse(url).netloc.lower().split(":")[0]
    labels = host.split(".")
    return ".".join(labels[-2:]) if len(labels) >= 2 else host


# --- the feeds belong to their publishers -----------------------------------

def test_every_registered_feed_url_belongs_to_its_publisher() -> None:
    """A FeedSpec hangs off the descriptor that actually publishes it.

    The check is the domain, not the display name: a feed stamped "SEC Press
    Releases" but served from someone else's host is exactly the identity
    confusion this bead removed.
    """
    seen = 0
    for source in all_sources():
        for feed in source.feeds:
            seen += 1
            assert source.homepage_url, (
                f"{source.key} publishes feed {feed.key!r} but has no homepage to "
                "identify it by"
            )
            assert _registrable_domain(feed.url) == _registrable_domain(source.homepage_url), (
                f"feed {feed.key!r} on descriptor {source.key!r} is served from "
                f"{urlparse(feed.url).netloc}, not from the publisher's own domain"
            )
    assert seen >= 3, "the catalog lost its publisher feeds"


def test_a_source_that_publishes_a_feed_is_a_publisher_not_an_aggregator() -> None:
    """The whole point: an item's authority is its publisher's authority.

    A feed hung off an AGGREGATOR descriptor would reintroduce the defect under
    a different URL.
    """
    for source in all_sources():
        if source.feeds:
            assert source.authority in {
                SourceAuthority.PRIMARY,
                SourceAuthority.OFFICIAL,
            }, f"{source.key} publishes feeds but is tiered {source.authority.value}"


def test_the_generic_news_bucket_publishes_no_feed_of_its_own() -> None:
    news = get("news")
    assert news is not None
    assert news.authority is SourceAuthority.AGGREGATOR
    assert news.feeds == ()


def test_an_item_from_a_registered_feed_reports_the_publishers_tier(monkeypatch) -> None:
    """Offline. Fetch every registered feed and walk each item back to the
    descriptor that published it: the tier it reports is the publisher's."""
    install_fake_session(monkeypatch, lambda url: FakeResponse(RSS))

    publisher_of = {feed["source"]: feed["publisher"] for feed in configured_feeds()}
    result = fetch_default_news()

    assert result.items, "no feed produced an item"
    tiers = set()
    for item in result.items:
        publisher = get(publisher_of[item.source])
        assert publisher is not None, item.source
        assert publisher.authority is not SourceAuthority.AGGREGATOR, item.source
        tiers.add(publisher.authority)
    assert tiers == {SourceAuthority.PRIMARY}


# --- no aggregator URL survives anywhere ------------------------------------

def test_no_link_builder_emits_a_google_news_url() -> None:
    keys = [source.key for source in all_sources()]
    for query in QUERIES:
        for link in build_source_search_links(query, keys):
            for host in AGGREGATOR_HOSTS:
                assert host not in link.url.lower(), (query, link.title, link.url)


def test_no_recommendation_row_embeds_a_google_news_url() -> None:
    rows = [rec for bucket in BUCKETS for rec in bucket["recommendations"]]
    assert rows
    for rec in rows:
        for host in AGGREGATOR_HOSTS:
            assert host not in rec.url.lower(), rec.rec_id


def test_every_coverage_bucket_still_recommends_something() -> None:
    """Removing the two aggregator rows must not leave a bucket with no answer."""
    for bucket in BUCKETS:
        assert bucket["recommendations"], bucket["key"]


def test_no_hygiene_marker_names_the_aggregator() -> None:
    for marker in MANUAL_SEARCH_URL_MARKERS:
        for host in AGGREGATOR_HOSTS:
            assert host not in marker


def test_dropping_the_marker_did_not_change_hygiene_for_such_a_url() -> None:
    """The removed marker was redundant: "/search", "search?" and
    "google.com/search" each already match a Google News search URL, so one
    arriving from stored results is still treated as a manual search."""
    assert is_manual_search_result(
        {"url": "https://news.google.com/search?q=inflation&hl=en-US", "title": "Google News search: inflation"}
    )


def test_no_google_news_url_is_left_in_the_application_tree() -> None:
    """Scans for the URL form ("//news.google.com"), not the bare host, so the
    comments recording why the route was removed are not themselves a failure."""
    offenders = [
        path.relative_to(LIVE_ROOT).as_posix()
        for path in LIVE_ROOT.rglob("*.py")
        if any(f"//{host}" in path.read_text(encoding="utf-8") for host in AGGREGATOR_HOSTS)
    ]
    assert not offenders, f"a news.google.com URL is still built in {offenders}"


# --- an aggregator is never on by default -----------------------------------

def test_no_aggregator_is_routed_or_preselected() -> None:
    """The measured defect: an AGGREGATOR source was selected_by_default=True,
    so it was ON for every query in an otherwise primary/official design."""
    for source in all_sources():
        if source.authority is SourceAuthority.AGGREGATOR:
            assert not source.enabled_by_default, source.key
            assert not source.selected_by_default, source.key


def test_the_generic_news_bucket_offers_no_link_page_and_no_fetch() -> None:
    news = get("news")
    assert news.link_builder is None
    assert news.fetch is None
    assert news.has_adapter is False
    assert build_source_search_links("latest economic news", ["news", "google_news"]) == []


def test_the_generic_news_bucket_is_still_a_usable_publisher_for_user_feeds() -> None:
    """Why the key stays. A user's own feed in REEQUITY_NEWS_FEEDS must name a
    publisher the catalog knows; this bucket is the honest home for one whose
    publisher it does not, and AGGREGATOR is the honest tier for it."""
    from services.research.sources import normalize

    assert normalize("google_news") == "news"
    assert normalize("general_news") == "news"
    assert get("news").category == "news"
