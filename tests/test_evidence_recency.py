"""Evidence is ranked by age as well as authority and topical match.

bd ReEquity-liz.2: "current economic trends" is a freshness requirement, and
before this nothing in the evidence pipeline scored age -- a 2019 FRED vintage
and this morning's print were interchangeable. Age has to be source-aware: a
government time series has a release calendar, a news item decays in days,
and a scholarly paper barely decays at all. One global half-life is wrong for
all three.

The live ranker is EvidencePacketBuilder.build (the Research Analyst prompt is
built from it), so that is where recency must act.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

from services.ai.research_analyst import ResearchAnalystService
from services.research.evidence_packet import EvidencePacketBuilder
from services.research.evidence_recency import (
    parse_published_at,
    recency_profile,
    recency_weight,
)
from services.research.newsroom_evidence_bridge import build_newsroom_evidence_packet

NOW = datetime(2026, 12, 22, 15, 0, tzinfo=timezone.utc)


def _ago(days: float) -> str:
    return (NOW - timedelta(days=days)).date().isoformat()


# --- parsing ---------------------------------------------------------------


@pytest.mark.parametrize(
    "text, expected",
    [
        ("2026-12-21", datetime(2026, 12, 21, tzinfo=timezone.utc)),
        ("2026-12-21T10:00:00Z", datetime(2026, 12, 21, 10, tzinfo=timezone.utc)),
        ("2026-12-21T10:00:00+00:00", datetime(2026, 12, 21, 10, tzinfo=timezone.utc)),
        ("Mon, 21 Dec 2026 10:00:00 GMT", datetime(2026, 12, 21, 10, tzinfo=timezone.utc)),
        ("2026-11", datetime(2026, 11, 1, tzinfo=timezone.utc)),
        ("2019", datetime(2019, 1, 1, tzinfo=timezone.utc)),
    ],
)
def test_published_dates_in_every_live_format_parse_to_utc(text, expected):
    assert parse_published_at(text) == expected


@pytest.mark.parametrize("text", ["", "n/a", "frequency n/a", None, "yesterday"])
def test_an_unparseable_date_is_none_not_now(text):
    assert parse_published_at(text) is None


# --- source-aware profiles ---------------------------------------------------


NEWS = recency_profile(source_type="major_news")
MONTHLY_SERIES = recency_profile(source_type="official", frequency="Monthly", series_id="CPIAUCSL")
PAPER = recency_profile(source_type="unknown", kind="scholarly_work")


def test_the_three_source_families_get_three_different_profiles():
    assert len({NEWS.name, MONTHLY_SERIES.name, PAPER.name}) == 3


def test_one_age_means_different_things_to_different_sources():
    # 45 days: the latest monthly print is still current, a news item is long
    # stale, and a paper has not aged at all.
    age = _ago(45)
    assert recency_weight(age, MONTHLY_SERIES, now=NOW) == 1.0
    assert recency_weight(age, PAPER, now=NOW) == 1.0
    assert recency_weight(age, NEWS, now=NOW) < 0.01


def test_news_decays_in_days():
    assert recency_weight(_ago(0.5), NEWS, now=NOW) == 1.0
    assert 0.0 < recency_weight(_ago(5), NEWS, now=NOW) < 1.0
    assert recency_weight(_ago(5), NEWS, now=NOW) > recency_weight(_ago(10), NEWS, now=NOW)


def test_a_2019_vintage_is_not_current_economic_evidence():
    assert recency_weight("2019-06-01", MONTHLY_SERIES, now=NOW) < 0.01


def test_series_frequency_sets_the_release_calendar():
    quarterly = recency_profile(source_type="official", frequency="Quarterly", series_id="GDPC1")
    daily = recency_profile(source_type="official", frequency="Daily", series_id="DGS10")
    # A quarterly series observed 120 days ago is its latest print; a daily
    # series that has not printed for 120 days is dead.
    assert recency_weight(_ago(120), quarterly, now=NOW) == 1.0
    assert recency_weight(_ago(120), daily, now=NOW) < 0.01


def test_a_series_without_a_stated_frequency_is_still_a_series():
    profile = recency_profile(source_type="official", series_id="UNRATE")
    assert profile.name == MONTHLY_SERIES.name


def test_a_paper_ages_slowly_but_does_age():
    assert recency_weight(_ago(2 * 365), PAPER, now=NOW) == 1.0
    old = recency_weight(_ago(15 * 365), PAPER, now=NOW)
    assert 0.0 < old < 1.0


def test_an_undated_item_cannot_claim_to_be_current():
    assert recency_weight("", NEWS, now=NOW) == 0.0
    assert recency_weight("", MONTHLY_SERIES, now=NOW) == 0.0


def test_a_future_date_is_treated_as_fresh_not_negative_age():
    assert recency_weight((NOW + timedelta(days=2)).isoformat(), NEWS, now=NOW) == 1.0


# --- the live ranker ---------------------------------------------------------


def _fred_item(date: str, **extra):
    return {
        "title": "CPIAUCSL: Consumer Price Index for All Urban Consumers",
        "summary": "Latest observation of the CPI.",
        "source": "FRED",
        "url": "https://fred.stlouisfed.org/series/CPIAUCSL",
        "published_at": date,
        "frequency": "Monthly",
        "series_id": "CPIAUCSL",
        **extra,
    }


def _news_item(title: str, date: str, **extra):
    return {
        "title": title,
        "summary": "Wire report.",
        "source": "Reuters",
        "url": f"https://www.reuters.com/{title.lower().replace(' ', '-')}",
        "published_at": date,
        **extra,
    }


def test_the_current_print_outranks_a_stale_vintage_of_the_same_series():
    stale, fresh = _fred_item("2019-06-01"), _fred_item(_ago(40))
    packet = EvidencePacketBuilder().build(
        question="What is inflation doing?", raw_items=[stale, fresh], max_items=1, now=NOW
    )
    assert [i.source.published_at for i in packet.items] == [fresh["published_at"]]


def test_fresh_news_outranks_week_old_news_of_equal_relevance():
    old, new = _news_item("Fed holds rates", _ago(9)), _news_item("Fed holds rates", _ago(1))
    packet = EvidencePacketBuilder().build(question="unrelated words", raw_items=[old, new], now=NOW)
    assert [i.source.published_at for i in packet.items] == [new["published_at"], old["published_at"]]


def test_recency_cannot_bury_highly_relevant_evidence():
    stale_relevant = _news_item("Stale but relevant", _ago(60), relevance=0.9)
    fresh_marginal = _news_item("Fresh but marginal", _ago(0.2), relevance=0.1)
    packet = EvidencePacketBuilder().build(
        question="zzz", raw_items=[fresh_marginal, stale_relevant], now=NOW
    )
    assert packet.items[0].title == "Stale but relevant"


def test_a_dated_item_is_never_ranked_below_an_undated_twin():
    undated, dated = _news_item("Same story", ""), _news_item("Same story", "2020-01-01")
    packet = EvidencePacketBuilder().build(question="zzz", raw_items=[undated, dated], now=NOW)
    assert packet.items[0].source.published_at == "2020-01-01"


# --- end to end: Newsroom store -> bridge -> analyst prompt ----------------


def _fred_card(latest_date: str) -> dict:
    """A card in the shape fred_newsroom_adapter emits: the date lives in metadata."""
    return {
        "id": f"fred-data-1-cpiaucsl-{latest_date}",
        "title": "CPIAUCSL: Consumer Price Index for All Urban Consumers",
        "source": "FRED",
        "url": "https://fred.stlouisfed.org/series/CPIAUCSL",
        "summary": "Latest CPI observation.",
        "kind": "fred-data",
        "confidence": "high",
        "metadata": {
            "connector": "fred",
            "series_id": "CPIAUCSL",
            "frequency": "Monthly",
            "latest_date": latest_date,
        },
    }


def test_the_bridge_keeps_the_date_of_a_fred_card():
    packet = build_newsroom_evidence_packet([_fred_card("2026-11-01")], question="inflation")
    assert packet["items"][0]["published_at"] == "2026-11-01"


def test_the_analyst_prompt_keeps_the_current_print_when_evidence_is_cut():
    fresh_date = (datetime.now(timezone.utc) - timedelta(days=40)).date().isoformat()
    stored = [_fred_card("2019-06-01"), _fred_card(fresh_date)]
    packet = build_newsroom_evidence_packet(stored, question="inflation", max_items=96)
    prompt = ResearchAnalystService().build_prompt("What is inflation doing?", packet["items"], max_items=1)
    assert [i.source.published_at for i in prompt.packet.items] == [fresh_date]
