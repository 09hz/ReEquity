"""Newsroom rows recognize the same catalog sources as before (bd ReEquity-8ce).

Three consumers read a source's name out of a Newsroom row's free text:
the evidence packet (publisher -> source type and "primary"), evidence
coverage (which link-less rows still count as evidence) and the router's
legacy bridge (row text -> source family). Each used to hold its own list of
source names. These tests pin what each answered per source, spelling by
spelling, before the lists moved onto the catalog descriptors.
"""
from __future__ import annotations

import pytest

from services.ai.tool_router.legacy_bridge import (
    detect_legacy_source_family,
    legacy_newsroom_item_to_evidence_row,
)
from services.research.evidence_coverage import analyze_evidence_coverage
from services.research.evidence_packet import classify_source_type, normalize_research_item
from services.research.sources import SourceAuthority, SourceDescriptor, catalog, register
from services.research.sources.descriptor import DiagnosticsSpec


def _packet(publisher: str, url: str = "") -> tuple[str, bool]:
    item = normalize_research_item({"title": "Row", "publisher": publisher, "url": url})
    return item.source.source_type, item.source.primary


def _counted(source: str) -> bool:
    coverage = analyze_evidence_coverage([{"source": source, "title": "Row"}])
    return coverage["source_like_item_count"] == 1


# --- evidence packet --------------------------------------------------------

PUBLISHERS_CLASSIFIED_OFFICIAL = (
    "FRED", "FRED / Federal Reserve Bank of St. Louis", "fred",
    "BLS", "bls",
    "BEA", "bea", "bea.gov",
    "Federal Reserve",
    "Treasury", "Treasury Fiscal Data", "U.S. Treasury Fiscal Data", "treasury",
    "treasury_fiscal_data", "us_treasury",
)
PUBLISHERS_CLASSIFIED_FILING = (
    "SEC", "SEC EDGAR", "sec", "sec_companyfacts", "sec_edgar", "sec_edgar_companyfacts",
)
PUBLISHERS_UNCLASSIFIED = (
    "federal_reserve_economic_data", "st_louis_fed",
    "U.S. Bureau of Labor Statistics", "bureau_of_labor_statistics",
    "U.S. Bureau of Economic Analysis", "bureau_of_economic_analysis",
    "fed", "federal_reserve", "federalreserve", "frb",
    "fiscal_data", "fiscaldata",
    "IMF", "International Monetary Fund", "imf",
    "World Bank", "world_bank", "worldbank",
    "WEF", "World Economic Forum", "wef",
    "General Economic News", "general_news", "google", "google_news", "news",
    "Google News",
    "OpenAlex", "openalex",
)


@pytest.mark.parametrize("publisher", PUBLISHERS_CLASSIFIED_OFFICIAL)
def test_publisher_naming_an_official_source_is_an_official_primary_record(publisher):
    assert _packet(publisher) == ("official", True)


@pytest.mark.parametrize("publisher", PUBLISHERS_CLASSIFIED_FILING)
def test_publisher_naming_the_sec_is_a_primary_filing(publisher):
    assert _packet(publisher) == ("filing", True)


@pytest.mark.parametrize("publisher", PUBLISHERS_UNCLASSIFIED)
def test_publisher_naming_no_recognized_source_stays_unclassified(publisher):
    assert _packet(publisher) == ("unknown", False)


def test_official_name_outranks_the_sec_in_one_publisher_string():
    assert classify_source_type("FRED data cited in an SEC filing") == "official"


def test_url_host_classifies_independently_of_the_publisher():
    assert _packet("", "https://fred.stlouisfed.org/series/CPIAUCSL") == ("official", True)
    assert _packet("", "https://www.sec.gov/edgar") == ("official", True)
    assert _packet("", "https://efts.sec.gov/LATEST/search-index") == ("filing", True)
    assert _packet("Reuters", "https://www.reuters.com/markets") == ("major_news", False)


# --- evidence coverage ------------------------------------------------------

SOURCES_COUNTED_WITHOUT_A_LINK = (
    "FRED", "fred", "BLS", "bls", "BEA", "bea", "Federal Reserve",
    "SEC EDGAR", "Treasury", "treasury", "news", "google news", "Google News",
)
SOURCES_NOT_COUNTED_WITHOUT_A_LINK = (
    "IMF", "International Monetary Fund", "imf",
    "World Bank", "world_bank", "worldbank",
    "WEF", "World Economic Forum", "wef",
    "OpenAlex", "openalex",
    "Reuters", "research analyst",
)


@pytest.mark.parametrize("source", SOURCES_COUNTED_WITHOUT_A_LINK)
def test_a_link_less_row_from_a_newsroom_source_counts_as_evidence(source):
    assert _counted(source)


@pytest.mark.parametrize("source", SOURCES_NOT_COUNTED_WITHOUT_A_LINK)
def test_a_link_less_row_from_any_other_source_does_not_count(source):
    assert not _counted(source)


def test_any_named_source_with_a_link_counts():
    coverage = analyze_evidence_coverage([
        {"source": "World Bank", "title": "Row", "url": "https://www.worldbank.org/x"},
    ])
    assert coverage["source_like_item_count"] == 1


# --- router legacy bridge ---------------------------------------------------

LEGACY_ITEM = {"title": "Row", "latest_value": "1.5", "series_id": "ABC", "ticker": "XYZ"}
RECOGNIZED = ["Official-source family recognized by router bridge."]
CONTEXT_ONLY = ["Context-only source; cannot override official facts."]

LEGACY_ROWS = {
    # spelling: (source_family, evidence_type, extra notes)
    **{s: ("FRED", "metadata_only_source_link", RECOGNIZED)
       for s in ("FRED", "FRED / Federal Reserve Bank of St. Louis", "fred")},
    **{s: ("SEC", "sec_companyfacts", RECOGNIZED)
       for s in ("SEC", "SEC EDGAR", "edgar", "sec", "sec_companyfacts", "sec_edgar",
                 "sec_edgar_companyfacts")},
    **{s: ("BLS", "metadata_only_source_link", RECOGNIZED) for s in ("BLS", "bls")},
    **{s: ("BEA", "bea_placeholder_or_legacy_row", RECOGNIZED) for s in ("BEA", "bea", "bea.gov")},
    "Federal Reserve": ("Federal Reserve", "research_link", []),
    **{s: ("Treasury", "research_link", [])
       for s in ("Treasury", "Treasury Fiscal Data", "U.S. Treasury Fiscal Data", "treasury",
                 "treasury_fiscal_data", "us_treasury")},
    **{s: (s, "research_link", [])
       for s in ("federal_reserve_economic_data", "st_louis_fed",
                 "U.S. Bureau of Labor Statistics", "bureau_of_labor_statistics",
                 "U.S. Bureau of Economic Analysis", "bureau_of_economic_analysis",
                 "fed", "federal_reserve", "federalreserve", "frb", "fiscal_data", "fiscaldata",
                 "IMF", "International Monetary Fund", "imf",
                 "World Bank", "world_bank", "worldbank")},
    **{s: (s, "research_link", CONTEXT_ONLY)
       for s in ("WEF", "World Economic Forum", "wef",
                 "General Economic News", "general_news", "google", "google_news", "news",
                 "Google News", "OpenAlex", "openalex")},
}


@pytest.mark.parametrize("spelling", sorted(LEGACY_ROWS))
def test_legacy_bridge_reads_a_source_row_into_the_same_family_and_shape(spelling):
    row = legacy_newsroom_item_to_evidence_row({"source": spelling, **LEGACY_ITEM})
    family, evidence_type, notes = LEGACY_ROWS[spelling]
    assert (row.source_family, row.evidence_type, row.notes[1:]) == (family, evidence_type, notes)


def test_legacy_sec_row_lifts_the_company_fact_value():
    row = legacy_newsroom_item_to_evidence_row({"source": "SEC", **LEGACY_ITEM})
    assert row.values == {"latest_value": "1.5", "series_id": "ABC", "ticker": "XYZ", "value": 1.5}


def test_legacy_timeseries_row_parses_latest_and_prior_values():
    row = legacy_newsroom_item_to_evidence_row({
        "source": "BLS", "title": "CPI",
        "summary": "Latest BLS value for CPIAUCSL: 321.2 on 2025-12-01. (Index, Monthly). Prior value: 320.1 on 2025-11-01.",
    })
    assert row.evidence_type == "macro_timeseries"
    assert row.values["latest_value"] == 321.2
    assert row.values["previous_value"] == 320.1


@pytest.mark.parametrize("item, family", [
    ({"url": "https://example.org/api/xbrl/companyfacts/CIK1.json"}, "SEC"),
    ({"url": "https://api.stlouisfed.org/x"}, "FRED"),
    ({"url": "https://example.org/timeseries/CUUR0000SA0"}, "BLS"),
    ({"title": "A Treasury auction"}, "Treasury"),
    ({"summary": "Federal Reserve minutes"}, "Federal Reserve"),
    ({"source": "Reuters"}, "Reuters"),
    ({}, "unknown"),
])
def test_legacy_bridge_recognizes_a_source_anywhere_in_the_row_text(item, family):
    assert detect_legacy_source_family(item) == family


# --- one owner: the catalog decides, not the consumers ----------------------
#
# The pins above are what each consumer answered before. What follows is what
# changed on purpose when the three lists became descriptor fields: a source is
# recognized by every name the catalog gives it, and a source registered later
# is recognized with no consumer edited.


def _spellings(source: SourceDescriptor) -> set[str]:
    names = (source.key, source.display_name, source.selector_label,
             source.policy_name, source.route_name, *source.aliases)
    return {name for name in names if name}


@pytest.mark.parametrize("source", catalog.all_sources(), ids=lambda source: source.key)
def test_every_name_of_a_source_counts_the_same_in_coverage(source):
    assert {_counted(name) for name in _spellings(source)} == {bool(source.newsroom_markers)}


def test_an_sec_alias_in_a_publisher_string_is_a_filing():
    # Was "unknown": the packet matched only "sec" while the bridge also knew
    # "edgar". One marker set now serves both.
    assert _packet("edgar") == ("filing", True)


def test_a_newly_registered_source_reaches_all_three_consumers(monkeypatch):
    monkeypatch.setattr(catalog, "_SOURCES", dict(catalog._SOURCES))
    register(SourceDescriptor(
        key="tomorrow_stats",
        display_name="Tomorrow Statistics Office",
        policy_name="TSO",
        category="macro_data",
        homepage_url="https://example.test/",
        description="A statistics office registered after these consumers were written.",
        ai_use="Test-only source.",
        authority=SourceAuthority.PRIMARY,
        enabled_by_default=False,
        newsroom_markers=("tomorrow statistics",),
        diagnostics=DiagnosticsSpec("TSO data", auto_fetch_allowed=True, evidence_shape="timeseries"),
    ))

    assert _packet("Tomorrow Statistics Office release") == ("official", True)
    assert _counted("Tomorrow Statistics Office")
    row = legacy_newsroom_item_to_evidence_row({"source": "Tomorrow Statistics Office", "title": "Row"})
    assert row.source_family == "TSO"
    # The timeseries branch, read off the descriptor's evidence_shape.
    assert row.evidence_type == "metadata_only_source_link"
    assert row.metadata["evidence_status"].startswith("metadata-only TSO source link")
    assert row.notes[1:] == RECOGNIZED


def test_an_unofficial_source_with_markers_is_not_a_primary_record(monkeypatch):
    monkeypatch.setattr(catalog, "_SOURCES", dict(catalog._SOURCES))
    register(SourceDescriptor(
        key="tomorrow_wire",
        display_name="Tomorrow Wire",
        category="news",
        homepage_url="https://example.test/",
        description="An aggregator registered after these consumers were written.",
        ai_use="Test-only source.",
        authority=SourceAuthority.AGGREGATOR,
        enabled_by_default=False,
        newsroom_markers=("tomorrow wire",),
    ))

    assert _packet("Tomorrow Wire") == ("unknown", False)
    assert _counted("Tomorrow Wire")
    assert detect_legacy_source_family({"source": "Tomorrow Wire"}) == "Tomorrow Wire"
