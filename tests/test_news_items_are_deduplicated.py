"""One story carried by many feeds is one piece of evidence (bd ReEquity-liz.5).

Offline by construction: nothing here opens a socket. The one test that walks
the whole feed path fakes the transport with ``fake_http.install_fake_session``,
the pattern established by ``test_news_feed_configuration.py``.

What these tests hold in place:

* a tracking parameter, a fragment, a trailing slash, host case and a redirect
  wrapper are not identity;
* a rewritten headline for the same story collapses, and two genuinely
  different stories that share most of their words do NOT — the threshold is
  pinned from BOTH sides on purpose, because the dangerous future "improvement"
  is the one that merges distinct evidence;
* the survivor reports every publisher that carried it, in a typed list;
* coverage reports items and stories as separate numbers;
* there is exactly one deduplication implementation, and both the feed path and
  the brief path reach it.
"""
from __future__ import annotations

import json

import pytest

from fake_http import FakeResponse, install_fake_session
from services.research import news_feeds
from services.research.dedupe import (
    CARRIERS_FIELD,
    MIN_TITLE_TOKENS,
    TITLE_SIMILARITY_THRESHOLD,
    canonical_url,
    collapse_duplicate_items,
    story_count,
    title_similarity,
    titles_describe_one_story,
)
from services.research.evidence_coverage import analyze_evidence_coverage, coverage_to_markdown
from services.research.news_feeds import (
    FEEDS_ENV_VAR,
    FeedResult,
    NewsItem,
    configured_feeds,
    fetch_default_news,
)

PRESS_RELEASE = "https://www.federalreserve.gov/newsevents/pressreleases/monetary20261214a.htm"

#: The real headline of the press release, as the Fed publishes it.
FED_HEADLINE = "Federal Reserve issues FOMC statement on monetary policy"


@pytest.fixture(autouse=True)
def _sec_contact_is_configured(sec_contact_configured):
    """These fakes answer sec.gov, and SEC requests need a contact email.

    bd ReEquity-6ib: without one the app refuses to send the request at all,
    so the module runs as a configured install. The unconfigured case has its
    own tests in tests/test_sec_requests_carry_a_contact.py.
    """


def item(title: str, source: str, url: str = "", **extra) -> dict[str, object]:
    return {"title": title, "source": source, "url": url, **extra}


# --------------------------------------------------------------------------
# 1. Canonical URL
# --------------------------------------------------------------------------


@pytest.mark.parametrize("variant", [
    PRESS_RELEASE,
    PRESS_RELEASE + "?utm_source=newsletter&utm_medium=email&utm_campaign=daily",
    PRESS_RELEASE + "#statement",
    PRESS_RELEASE + "/",
    PRESS_RELEASE.replace("www.federalreserve.gov", "WWW.FederalReserve.GOV"),
    PRESS_RELEASE.replace("www.", ""),
    PRESS_RELEASE + "?fbclid=abc123&gclid=def456",
    "https://news.google.com/rss/articles/CBMi?url="
    + PRESS_RELEASE.replace(":", "%3A").replace("/", "%2F")
    + "&hl=en-US",
])
def test_tracking_and_wrapping_are_not_identity(variant):
    assert canonical_url(variant) == canonical_url(PRESS_RELEASE)


def test_a_meaningful_query_parameter_survives():
    with_id = PRESS_RELEASE + "?id=7&utm_source=wire"
    assert canonical_url(with_id) != canonical_url(PRESS_RELEASE)
    assert "id=7" in canonical_url(with_id)
    assert "utm_source" not in canonical_url(with_id)


def test_the_same_story_under_a_tracking_parameter_is_one_item():
    collapsed = collapse_duplicate_items([
        item(FED_HEADLINE, "Federal Reserve Press Releases", PRESS_RELEASE),
        item(FED_HEADLINE, "Wire Service", PRESS_RELEASE + "?utm_source=wire"),
    ])
    assert len(collapsed) == 1
    assert collapsed[0]["url"] == PRESS_RELEASE  # the first seen survives, unedited


def test_items_without_a_url_are_never_merged_by_url():
    collapsed = collapse_duplicate_items([
        item("Payrolls", "BLS Latest Numbers"),
        item("Inventories", "Census"),
    ])
    assert len(collapsed) == 2


# --------------------------------------------------------------------------
# 2. Title similarity — pinned from both sides
# --------------------------------------------------------------------------


def test_the_threshold_is_the_documented_number():
    assert TITLE_SIMILARITY_THRESHOLD == 0.8
    assert MIN_TITLE_TOKENS == 4


REPUBLISHED = [
    # A wire appends its own name.
    "Federal Reserve Issues FOMC Statement on Monetary Policy - Reuters",
    # Capitalisation, punctuation and a possessive are not meaning.
    "FEDERAL RESERVE ISSUES FOMC STATEMENT ON MONETARY POLICY.",
    # Stopwords carry no identity.
    "Federal Reserve issues the FOMC statement on monetary policy",
]

DIFFERENT_STORY = [
    # Same subject, same vocabulary, different news. The nearest miss in the
    # set: 0.667, and it must stay a miss.
    "Federal Reserve issues FOMC statement on balance sheet policy",
    "Federal Reserve minutes show FOMC split on monetary policy outlook",
    # The shape of this repo's own generated evidence titles: one token apart,
    # and that token is the whole point of the row. 0.75 — just under the line,
    # which is why the line is where it is.
    "Federal Reserve issues FOMC statement on monetary guidance",
]


@pytest.mark.parametrize("headline", REPUBLISHED)
def test_a_republished_headline_is_the_same_story(headline):
    assert title_similarity(FED_HEADLINE, headline) >= TITLE_SIMILARITY_THRESHOLD
    assert titles_describe_one_story(FED_HEADLINE, headline)


@pytest.mark.parametrize("headline", DIFFERENT_STORY)
def test_overlapping_words_are_not_the_same_story(headline):
    assert title_similarity(FED_HEADLINE, headline) < TITLE_SIMILARITY_THRESHOLD
    assert not titles_describe_one_story(FED_HEADLINE, headline)
    assert len(collapse_duplicate_items([
        item(FED_HEADLINE, "Federal Reserve Press Releases", PRESS_RELEASE),
        item(headline, "Wire Service", "https://wire.example/other"),
    ])) == 2


@pytest.mark.parametrize("left, right", [
    # Distinct evidence rows this repo generates, one identifier apart.
    ("SEC / filings search - NVDA current-quarter guidance",
     "SEC / filings search - AMD current-quarter guidance"),
    ("FRED DGS2 - 2-Year Treasury Yield", "FRED DGS10 - 10-Year Treasury Yield"),
    ("FRED CPIAUCSL - Consumer Price Index", "FRED CPILFESL - Core CPI"),
    ("FRED IPMAN - Manufacturing Industrial Production",
     "FRED INDPRO - Industrial Production"),
])
def test_near_identical_evidence_titles_stay_separate(left, right):
    """The measured near-misses that set the threshold. Over-merging these
    would destroy evidence, which is strictly worse than inflating a count."""
    assert title_similarity(left, right) < TITLE_SIMILARITY_THRESHOLD
    assert len(collapse_duplicate_items([
        item(left, "FRED", "https://example.test/a"),
        item(right, "FRED", "https://example.test/b"),
    ])) == 2


def test_a_short_headline_is_never_merged_on_similarity_alone():
    """Three significant words tell you too little. Even a perfect token match
    is not enough below MIN_TITLE_TOKENS — only a URL match is."""
    short = "Fed holds rates"
    assert title_similarity(short, "Fed Holds Rates.") == 1.0
    assert not titles_describe_one_story(short, "Fed Holds Rates.")
    assert len(collapse_duplicate_items([
        item(short, "Wire A", "https://a.example/1"),
        item("Fed Holds Rates.", "Wire B", "https://b.example/2"),
    ])) == 2


# --------------------------------------------------------------------------
# 3. Collapse, do not drop: the survivor names its publishers
# --------------------------------------------------------------------------


def test_the_collapsed_item_reports_every_publisher_that_carried_it():
    collapsed = collapse_duplicate_items([
        item(FED_HEADLINE, "Federal Reserve Press Releases", PRESS_RELEASE),
        item(FED_HEADLINE, "Wire Service", PRESS_RELEASE + "?utm_source=wire"),
        item(REPUBLISHED[0], "Aggregator", "https://aggregator.example/fed-fomc"),
    ])
    assert len(collapsed) == 1
    carriers = collapsed[0][CARRIERS_FIELD]
    assert carriers == ["Federal Reserve Press Releases", "Wire Service", "Aggregator"]
    # Typed: a list of publisher names, not a sentence.
    assert isinstance(carriers, list)
    assert all(isinstance(name, str) for name in carriers)


def test_collapsing_copies_and_never_mutates_the_input():
    rows = [
        item(FED_HEADLINE, "Federal Reserve Press Releases", PRESS_RELEASE),
        item(FED_HEADLINE, "Wire Service", PRESS_RELEASE + "#top"),
    ]
    before = json.dumps(rows, sort_keys=True)
    collapse_duplicate_items(rows)
    assert json.dumps(rows, sort_keys=True) == before


def test_carriers_already_recorded_are_carried_forward():
    collapsed = collapse_duplicate_items([
        item(FED_HEADLINE, "A", PRESS_RELEASE, carried_by=["A", "B"]),
        item(FED_HEADLINE, "C", PRESS_RELEASE),
    ])
    assert collapsed[0][CARRIERS_FIELD] == ["A", "B", "C"]


def test_a_news_item_carries_its_publishers_in_a_typed_field():
    stories = collapse_duplicate_items([
        NewsItem(title=FED_HEADLINE, source="Federal Reserve Press Releases", url=PRESS_RELEASE),
        NewsItem(title=FED_HEADLINE, source="Wire Service", url=PRESS_RELEASE + "?utm_source=w"),
    ])
    assert len(stories) == 1
    assert stories[0].carried_by == ["Federal Reserve Press Releases", "Wire Service"]
    assert stories[0].to_dict()["carried_by"] == ["Federal Reserve Press Releases", "Wire Service"]


# --------------------------------------------------------------------------
# 4. Coverage counts stories and items distinctly
# --------------------------------------------------------------------------


def syndicated_across(count: int) -> list[dict[str, object]]:
    """One Fed press release, carried by ``count`` different feeds."""
    return [
        item(FED_HEADLINE, f"Feed {n}", f"{PRESS_RELEASE}?utm_source=feed{n}")
        for n in range(count)
    ]


def test_a_four_feed_syndication_is_not_four_pieces_of_evidence():
    coverage = analyze_evidence_coverage(syndicated_across(4))
    assert coverage["input_item_count"] == 4          # raw rows, meaning unchanged
    assert coverage["source_like_item_count"] == 4    # raw rows, meaning unchanged
    assert coverage["story_count"] == 1               # the honest measure
    assert coverage["source_like_story_count"] == 1
    assert coverage["duplicate_item_count"] == 3


def test_coverage_separates_five_items_from_two_stories():
    rows = syndicated_across(4) + [
        item("BLS reports consumer price index rose in November",
             "BLS Latest Numbers", "https://www.bls.gov/news.release/cpi.htm"),
    ]
    coverage = analyze_evidence_coverage(rows)
    assert (coverage["input_item_count"], coverage["story_count"]) == (5, 2)


def test_the_brief_says_how_many_stories_not_just_how_many_items():
    markdown = coverage_to_markdown(analyze_evidence_coverage(syndicated_across(4)))
    assert "4 item(s), 1 distinct story/stories" in markdown
    assert "3 syndicated duplicate(s) collapsed" in markdown


def test_distinct_evidence_still_counts_once_each():
    rows = [
        item("FRED DGS2 - 2-Year Treasury Yield", "FRED",
             "https://fred.stlouisfed.org/series/DGS2"),
        item("FRED DGS10 - 10-Year Treasury Yield", "FRED",
             "https://fred.stlouisfed.org/series/DGS10"),
    ]
    coverage = analyze_evidence_coverage(rows)
    assert coverage["story_count"] == 2
    assert coverage["duplicate_item_count"] == 0
    assert "rates" in coverage["present_keys"]


def test_coverage_presence_survives_collapsing():
    """A bucket token may sit on the duplicate rather than the survivor.
    Presence must not disappear when the duplicate is collapsed away."""
    rows = [
        item(FED_HEADLINE, "Federal Reserve Press Releases", PRESS_RELEASE),
        item(FED_HEADLINE + " (VIXCLS reaction)", "Wire", PRESS_RELEASE + "?utm_source=w"),
    ]
    coverage = analyze_evidence_coverage(rows)
    assert coverage["story_count"] == 1
    assert "risk" in coverage["present_keys"]


# --------------------------------------------------------------------------
# 5. Exactly one implementation, reachable from both paths
# --------------------------------------------------------------------------


def test_the_feed_path_and_the_brief_path_share_one_deduper():
    from services.research import dedupe, evidence_coverage

    assert news_feeds.collapse_duplicate_items is dedupe.collapse_duplicate_items
    assert evidence_coverage.collapse_duplicate_items is dedupe.collapse_duplicate_items


def test_the_brief_layer_deduper_is_gone():
    """_dedupe_brief_items was an exact-match dedupe running after coverage had
    already counted. Two implementations of one concept is a bug, not a
    migration (AGENTS.md rule 6), so it did not survive this change."""
    from services.research import newsroom_callbacks

    assert not hasattr(newsroom_callbacks, "_dedupe_brief_items")


def test_no_second_deduper_hides_in_the_research_package():
    from pathlib import Path

    research = Path(news_feeds.__file__).parent
    owners = {
        path.name
        for path in research.rglob("*.py")
        if "def collapse_duplicate_items" in path.read_text(encoding="utf-8")
    }
    assert owners == {"dedupe.py"}


# --------------------------------------------------------------------------
# 6. End to end over the real feed path, offline
# --------------------------------------------------------------------------


def rss(*titles: str) -> str:
    items = "".join(
        f"<item><title>{title}</title><link>{PRESS_RELEASE}?utm_source={n}</link></item>"
        for n, title in enumerate(titles)
    )
    return f"<rss><channel>{items}</channel></rss>"


@pytest.fixture(autouse=True)
def clean_feed_state(monkeypatch):
    monkeypatch.delenv(FEEDS_ENV_VAR, raising=False)
    monkeypatch.setattr(news_feeds, "_last_polls", {})


def test_one_press_release_on_every_built_in_feed_reads_as_one_story(monkeypatch):
    install_fake_session(monkeypatch, lambda url: FakeResponse(rss(FED_HEADLINE)))
    result = fetch_default_news()

    # Derived, not literal: bd ReEquity-liz.4 added the BEA feed and would have
    # broken a hard-coded 3 here. The invariant is "every feed answered
    # truthfully, and all of those copies are ONE story", for however many
    # publisher feeds ship -- not how many there are.
    feed_count = len([feed for feed in configured_feeds() if feed["enabled"]])
    assert feed_count >= 4, "the catalog lost its publisher feeds"

    assert len(result.items) == feed_count   # every feed answered, truthfully
    assert len(result.stories) == 1          # one press release
    assert len(result.stories[0].carried_by) == feed_count
    assert result.to_dict()["story_count"] == 1
    assert result.to_dict()["item_count"] == feed_count


def test_the_research_brief_counts_stories_and_names_the_carriers(monkeypatch):
    from services.research import research_brief as rb

    def fake(per_feed=3, timeout=12):
        return FeedResult(
            items=[
                NewsItem(title=FED_HEADLINE, source="Federal Reserve Press Releases",
                         url=PRESS_RELEASE, published="2026-12-14T14:00:00+00:00"),
                NewsItem(title=REPUBLISHED[0], source="Wire Service",
                         url=PRESS_RELEASE + "?utm_source=wire",
                         published="2026-12-14T14:02:00+00:00"),
            ],
            errors=[],
        )

    monkeypatch.setattr(rb, "fetch_default_news", fake)
    brief = rb.ResearchBriefBuilder().build(include_news=True)

    assert len(brief.news) == 1
    assert brief.news[0]["carried_by"] == ["Federal Reserve Press Releases", "Wire Service"]
    assert "Carried by 2 publishers" in brief.to_markdown()


def test_story_count_is_the_same_answer_as_collapsing():
    rows = syndicated_across(4)
    assert story_count(rows) == len(collapse_duplicate_items(rows)) == 1
