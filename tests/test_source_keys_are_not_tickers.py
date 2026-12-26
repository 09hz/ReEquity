"""A source's own key is never read as a stock ticker (bd ReEquity-oqq).

Both ticker extractors used to keep a hand-written list of source names to
skip, and the two lists disagreed: neither knew "FRED", so a query about FRED
data was treated as a question about a company called FRED and routed to SEC
company search. The skip list now comes from the catalog.
"""
from __future__ import annotations

import pytest

from services.research import query_planner, source_relevance
from services.research.sources import SourceDescriptor, catalog

EXTRACTORS = [query_planner.extract_tickers, source_relevance.extract_tickers]


@pytest.mark.parametrize("extract", EXTRACTORS, ids=["query_planner", "source_relevance"])
def test_catalog_source_keys_are_not_tickers(extract):
    assert extract("FRED SEC BLS BEA FED IMF WEF NEWS data") == ()


@pytest.mark.parametrize("extract", EXTRACTORS, ids=["query_planner", "source_relevance"])
def test_real_tickers_are_still_extracted(extract):
    assert extract("MSFT and $NVDA versus FRED CPI") == ("MSFT", "NVDA")


@pytest.mark.parametrize("extract", EXTRACTORS, ids=["query_planner", "source_relevance"])
def test_a_newly_registered_source_key_is_not_a_ticker(extract, monkeypatch):
    monkeypatch.setattr(catalog, "_SOURCES", dict(catalog._SOURCES))
    assert extract("ZQX outlook") == ("ZQX",)
    catalog.register(SourceDescriptor(
        key="zqx",
        display_name="ZQX Statistics",
        category="macro_data",
        homepage_url="https://example.invalid/",
        description="Test-only source.",
        ai_use="Test-only source.",
        enabled_by_default=False,
    ))
    assert extract("ZQX outlook") == ()
