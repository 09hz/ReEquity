"""Tests that feed outages never enter the research evidence set.

bd ReEquity-liz.1. `fetch_default_news()` used to append a synthetic NewsItem
titled "Feed unavailable: <source>" to its results list whenever a feed raised,
with `published=datetime.now()`. A DNS failure or timeout therefore entered the
research pipeline as a news item, and because it carried the current timestamp
it sorted as the FRESHEST item in the set — so anything counting items, scoring
coverage or gating evidence quality treated an outage as the most recent
evidence available.

Every test here is offline: the fetch function is monkeypatched. Nothing in this
file touches the network.
"""
from __future__ import annotations

from datetime import datetime, timezone

import pytest

from services.research import news_feeds
from services.research.news_feeds import (
    FeedError,
    FeedResult,
    NewsItem,
    fetch_default_news,
)

pytestmark = pytest.mark.smoke


@pytest.fixture
def two_feeds(monkeypatch):
    """Two default feeds, so one can fail while the other succeeds."""
    monkeypatch.setattr(
        news_feeds,
        "DEFAULT_FEEDS",
        [
            {"key": "good", "source": "Good Source", "url": "https://good.example/rss"},
            {"key": "bad", "source": "Bad Source", "url": "https://bad.example/rss"},
        ],
    )


@pytest.fixture
def one_good_one_failing(monkeypatch, two_feeds):
    def fake_fetch(url, source="", per_feed=5, timeout=12):
        if "bad.example" in url:
            raise TimeoutError("simulated network timeout")
        return [
            NewsItem(
                title="Real headline",
                source=source,
                url="https://good.example/a",
                published="2026-01-01T00:00:00+00:00",
                summary="genuine item",
            )
        ]

    monkeypatch.setattr(news_feeds, "fetch_rss_feed", fake_fetch)


class TestFailuresStayOutOfItems:
    def test_failed_feed_is_not_in_items(self, one_good_one_failing):
        result = fetch_default_news()
        assert isinstance(result, FeedResult)
        assert len(result.items) == 1
        assert result.items[0].title == "Real headline"

    def test_no_pseudo_item_titled_feed_unavailable(self, one_good_one_failing):
        """The exact shape of the old bug."""
        result = fetch_default_news()
        titles = [i.title for i in result.items]
        assert not any("unavailable" in t.lower() for t in titles), titles
        assert not any("Bad Source" == i.source for i in result.items)

    def test_failure_is_reported_on_the_error_channel(self, one_good_one_failing):
        result = fetch_default_news()
        assert len(result.errors) == 1
        err = result.errors[0]
        assert isinstance(err, FeedError)
        assert err.source == "Bad Source"
        assert "TimeoutError" in err.error
        assert "simulated network timeout" in err.error

    def test_ok_flag_reflects_failures(self, one_good_one_failing):
        assert fetch_default_news().ok is False

    def test_failure_timestamp_is_tz_aware_and_not_called_published(
        self, one_good_one_failing
    ):
        """The old pseudo-item used a NAIVE datetime.now() in `published`.

        Naming it `failed_at` and making it tz-aware is what stops it being
        read as a publication time and sorted against real items.
        """
        err = fetch_default_news().errors[0]
        parsed = datetime.fromisoformat(err.failed_at)
        assert parsed.tzinfo is not None
        assert not hasattr(err, "published")

    def test_an_outage_is_never_the_freshest_item(self, one_good_one_failing):
        """The precise harm: outages used to outrank all real news.

        The real item here is dated 2026-01-01; a now()-stamped pseudo-item
        would sort above it. There must be no pseudo-item to sort at all.
        """
        result = fetch_default_news()
        now = datetime.now(timezone.utc).isoformat()
        for item in result.items:
            assert item.published < now or item.published == "", item
            assert item.published.startswith("2026-01-01")


class TestAllFeedsFailing:
    def test_total_outage_yields_no_items_and_all_errors(self, monkeypatch, two_feeds):
        def always_fail(url, source="", per_feed=5, timeout=12):
            raise ConnectionError("no network")

        monkeypatch.setattr(news_feeds, "fetch_rss_feed", always_fail)
        result = fetch_default_news()
        assert result.items == []
        assert len(result.errors) == 2
        assert result.ok is False

    def test_total_outage_does_not_look_like_a_quiet_news_day(
        self, monkeypatch, two_feeds
    ):
        """An empty evidence set plus a loud error channel, not fake evidence."""
        monkeypatch.setattr(
            news_feeds,
            "fetch_rss_feed",
            lambda *a, **k: (_ for _ in ()).throw(ConnectionError("down")),
        )
        payload = fetch_default_news().to_dict()
        assert payload["items"] == []
        assert payload["ok"] is False
        assert len(payload["errors"]) == 2


class TestAllFeedsHealthy:
    def test_no_errors_when_every_feed_works(self, monkeypatch, two_feeds):
        monkeypatch.setattr(
            news_feeds,
            "fetch_rss_feed",
            lambda url, source="", per_feed=5, timeout=12: [
                NewsItem(title="h", source=source, published="2026-01-01T00:00:00+00:00")
            ],
        )
        result = fetch_default_news()
        assert len(result.items) == 2
        assert result.errors == []
        assert result.ok is True


class TestResearchBriefSurfacesOutages:
    """The caller was updated in the same change, not left half-migrated."""

    def _brief(self, monkeypatch, failing: bool):
        from services.research import research_brief as rb

        def fake(per_feed=3, timeout=12):
            if failing:
                return FeedResult(
                    items=[],
                    errors=[
                        FeedError(
                            source="Bad Source",
                            url="https://bad.example/rss",
                            error="TimeoutError: simulated",
                            failed_at="2026-11-27T00:00:00+00:00",
                        )
                    ],
                )
            return FeedResult(
                items=[
                    NewsItem(
                        title="Real headline",
                        source="Good Source",
                        published="2026-01-01T00:00:00+00:00",
                    )
                ],
                errors=[],
            )

        monkeypatch.setattr(rb, "fetch_default_news", fake)
        return rb.ResearchBriefBuilder().build(include_news=True)

    def test_outage_appears_in_feed_errors_not_news(self, monkeypatch):
        brief = self._brief(monkeypatch, failing=True)
        assert brief.news == []
        assert len(brief.feed_errors) == 1
        assert brief.feed_errors[0]["source"] == "Bad Source"

    def test_outage_adds_a_coverage_warning_note(self, monkeypatch):
        brief = self._brief(monkeypatch, failing=True)
        warnings = [n for n in brief.notes if "COVERAGE WARNING" in n]
        assert warnings, brief.notes
        assert "Bad Source" in warnings[0]

    def test_markdown_reports_failures_as_not_evidence(self, monkeypatch):
        md = self._brief(monkeypatch, failing=True).to_markdown()
        assert "Feed Failures (not evidence)" in md
        assert "Bad Source" in md
        # The failure must not be rendered under the news heading.
        assert "Recent News Feed Items" not in md

    def test_healthy_brief_has_no_warning_and_no_failure_section(self, monkeypatch):
        brief = self._brief(monkeypatch, failing=False)
        assert brief.feed_errors == []
        assert not [n for n in brief.notes if "COVERAGE WARNING" in n]
        md = brief.to_markdown()
        assert "Feed Failures" not in md
        assert "Real headline" in md
