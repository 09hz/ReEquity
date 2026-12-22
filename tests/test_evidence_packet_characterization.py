"""Characterization tests for the live research EvidencePacket public API.

These tests pin the evidence context that is sent to the Research Analyst
model.  The packet timestamp is injected only into the in-memory packet before
each snapshot, so as_dict(), markdown rendering, and source_links() retain
created_at while wall-clock time cannot make a golden nondeterministic.
"""
from __future__ import annotations

from collections.abc import Iterator, Mapping
from typing import Any

import pytest

from services.research.evidence_packet import EvidencePacketBuilder

pytestmark = pytest.mark.characterization

FIXED_CREATED_AT = "2026-01-02T14:30:00+00:00"


def _snapshot(packet, *, max_summary_chars: int = 800) -> dict[str, Any]:
    packet.created_at = FIXED_CREATED_AT
    return {
        "as_dict": packet.as_dict(),
        "markdown": packet.to_markdown(max_summary_chars=max_summary_chars),
        "source_links": packet.source_links(),
    }


def _build(
    raw_items: list[Any] | tuple[Any, ...],
    *,
    question: str = "What evidence supports the outlook?",
    symbol: str = "AAPL",
    topic: str = "earnings",
    max_items: int = 12,
):
    return EvidencePacketBuilder().build(
        question=question,
        raw_items=raw_items,
        symbol=symbol,
        topic=topic,
        max_items=max_items,
    )


def test_source_classification_official_filing_news_blog_and_fallback(golden):
    packet = _build([
        {"title": "Official domain", "url": "https://fred.stlouisfed.org/data/series", "publisher": "Example", "values": {}},
        {"title": "Official publisher", "url": "https://example.com/report", "publisher": "FRED", "values": {}},
        {"title": "SEC publisher", "url": "https://example.com/filing", "publisher": "SEC EDGAR", "values": {}},
        {"title": "SEC host", "url": "https://sec.gov/Archives/report.htm", "publisher": "EDGAR", "values": {}},
        {"title": "Major domain", "url": "https://www.reuters.com/world/report", "publisher": "Wire Desk", "values": {}},
        {"title": "Major publisher", "url": "https://example.com/bloomberg-copy", "publisher": "Bloomberg", "values": {}},
        {"title": "Blog", "url": "https://analysis.substack.com/p/report", "publisher": "Market Substack", "values": {}},
        {"title": "Unknown fallback", "url": "https://example.net/report", "publisher": "Example Net", "values": {}},
        {"title": "Explicit research", "url": "https://example.com/research", "publisher": "Research Desk", "source_type": "research", "values": {}},
        {"title": "Explicit news remap", "url": "https://example.com/news", "publisher": "News Desk", "type": "news", "values": {}},
    ])
    golden("evidence_packet_source_classification", _snapshot(packet))


def test_normalization_resolves_alternate_keys_nested_source_and_scalar_values(golden):
    packet = _build([
        {
            "headline": "AAPL quarterly headline",
            "snippet": "Summary resolved through the alternate snippet key.",
            "link": "https://example.com/article",
            "source_name": "Alternate Publisher",
            "series_id": "GDP",
            "value": "3.2",
            "values": {},
            "highlights": "single highlight",
            "tickers": "aapl",
            "published_at": "2026-01-01",
        },
        {
            "title": "Nested source item",
            "summary": "AAPL appears only in this summary.",
            "source": {"name": "Nested Wire", "url": "https://example.com/nested"},
            "values": "scalar-value",
            "highlights": "one",
            "tickers": ["MSFT"],
        },
        {
            "name": "Name-key title",
            "description": "Description-key summary",
            "source_url": "https://example.com/third",
            "agency": "Agency Publisher",
            "values": {},
            "metrics": {"growth": 7},
            "key_points": ["first", "second"],
        },
    ])
    golden("evidence_packet_normalization", _snapshot(packet))


class ThrowingAttributeMapping(Mapping[str, Any]):
    def __getitem__(self, key: str) -> Any:
        raise RuntimeError(f"attribute access threw for {key}")

    def __iter__(self) -> Iterator[str]:
        return iter(())

    def __len__(self) -> int:
        return 0

    def __getattribute__(self, name: str) -> Any:
        if name == "keys":
            raise RuntimeError("keys attribute access threw")
        return super().__getattribute__(name)


def test_normalization_error_object_uses_fallback_item(golden):
    packet = _build([ThrowingAttributeMapping()])
    golden("evidence_packet_normalization_fallback", _snapshot(packet))


def test_empty_packet_has_no_evidence_warning(golden):
    packet = _build([], question="  ", topic="", symbol="")
    golden("evidence_packet_empty", _snapshot(packet))


def test_truncation_pins_relevance_confidence_primary_and_url_sort(golden):
    packet = _build([
        {"title": "Rel high confidence high primary URL", "publisher": "Official Wire", "url": "https://fred.stlouisfed.org/data", "relevance": 0.9, "confidence": 0.9, "values": {}},
        {"title": "Rel high confidence high primary no URL", "publisher": "SEC", "relevance": 0.9, "confidence": 0.9, "values": {}},
        {"title": "Rel high confidence low primary URL", "publisher": "Reuters", "url": "https://reuters.com/world/report", "relevance": 0.9, "confidence": 0.9, "values": {}},
        {"title": "Rel high confidence lower confidence", "publisher": "Bloomberg", "url": "https://bloomberg.com/report", "relevance": 0.9, "confidence": 0.8, "values": {}},
        {"title": "Lower relevance", "publisher": "Unknown Wire", "url": "https://unknown.example/report", "relevance": 0.8, "confidence": 1.0, "values": {}},
    ], max_items=3)
    golden("evidence_packet_truncation_sort", _snapshot(packet))


def test_no_direct_source_link_warning(golden):
    packet = _build([
        {"title": "Filing without URL", "publisher": "SEC", "source_type": "filing", "values": {}},
    ])
    golden("evidence_packet_no_direct_source_link", _snapshot(packet))


def test_no_primary_source_warning(golden):
    packet = _build([
        {"title": "Wire A", "publisher": "Reuters", "url": "https://reuters.com/a", "values": {}},
        {"title": "Wire B", "publisher": "Bloomberg", "url": "https://bloomberg.com/b", "values": {}},
    ])
    golden("evidence_packet_no_primary_source", _snapshot(packet))


def test_single_publisher_warning(golden):
    packet = _build([
        {"title": "First", "publisher": "Research Desk", "url": "https://example.com/first", "values": {}},
        {"title": "Second", "publisher": "Research Desk", "url": "https://example.com/second", "values": {}},
    ])
    golden("evidence_packet_single_publisher", _snapshot(packet))


def test_zero_max_items_keeps_one_item(golden):
    packet = _build([
        {"title": "Only item", "publisher": "FRED", "url": "https://fred.stlouisfed.org/only", "values": {}},
    ], max_items=0)
    golden("evidence_packet_zero_max_items", _snapshot(packet))


def test_default_question_and_topic_substitutions(golden):
    packet = _build([], question="", topic="", symbol="")
    golden("evidence_packet_default_question_topic", _snapshot(packet))


def test_markdown_pins_summary_highlight_value_symbol_and_validity_rendering(golden):
    with_symbol = _build([
        {
            "title": "Official high validity",
            "summary": "S" * 850,
            "publisher": "FRED",
            "url": "https://fred.stlouisfed.org/series",
            "values": {f"k{i}": i for i in range(10)},
            "highlights": [f"highlight-{i}" for i in range(7)],
        },
        {
            "title": "Major news medium-high validity",
            "publisher": "Reuters",
            "url": "https://reuters.com/report",
            "values": {},
        },
        {
            "title": "Blog medium validity",
            "publisher": "Substack",
            "url": "https://example.substack.com/report",
            "values": {},
        },
        {
            "title": "Unknown low validity",
            "publisher": "Anonymous",
            "values": {},
        },
    ], symbol="AAPL")
    without_symbol = _build([
        {"title": "No symbol item", "publisher": "FRED", "url": "https://fred.stlouisfed.org/no-symbol", "values": {}},
    ], symbol="")
    golden("evidence_packet_rendering_limits", {
        "with_symbol": _snapshot(with_symbol, max_summary_chars=200),
        "without_symbol": _snapshot(without_symbol),
    })
