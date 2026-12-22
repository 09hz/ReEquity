"""The Research Analyst prompt must not contain Python method reprs.

bd ReEquity-i13. ``_get`` in services/research/evidence_packet.py fell back to
``getattr(obj, key)`` for every key, on dicts and strings alike. In the live
path the newsroom bridge hands the builder items with a plain-string
``source`` and no ``values`` key, so ``getattr("doi.org", "title")`` became the
publisher and ``getattr(item, "values")`` became the values. Every prompt the
model saw carried ``<built-in method title of str object at 0x...>``.

These tests drive the same path the live callback drives
(research_analyst_callbacks: build_newsroom_evidence_packet, then
ResearchAnalystService.build_prompt) with ordinary newsroom cards.
"""
from __future__ import annotations

from services.ai.research_analyst import ResearchAnalystService
from services.research.evidence_packet import normalize_research_item
from services.research.newsroom_evidence_bridge import build_newsroom_evidence_packet


NEWSROOM_CARDS = [
    {
        "title": "Fed holds rates",
        "summary": "The FOMC held the policy rate steady.",
        "source": "Reuters",
        "url": "https://www.reuters.com/markets/fed-holds",
        "published_at": "2026-12-20",
    },
    {
        "title": "CPI cools",
        "summary": "Core CPI rose 0.2% in November.",
        "source": "BLS",
        "url": "https://www.bls.gov/cpi/",
    },
]


def _context(cards):
    packet = build_newsroom_evidence_packet(cards, question="inflation", max_items=96)
    return ResearchAnalystService().build_prompt(question="inflation", raw_items=packet["items"]).context


def test_the_live_prompt_contains_no_method_repr():
    context = _context(NEWSROOM_CARDS)
    assert "built-in method" not in context
    assert "bound method" not in context


def test_a_card_without_values_renders_no_values_line():
    context = _context(NEWSROOM_CARDS)
    assert "Values:" not in context


def test_a_plain_string_source_names_the_publisher():
    context = _context(NEWSROOM_CARDS)
    lines = context.splitlines()
    assert any("Fed holds rates - Reuters;" in line for line in lines), lines
    assert any("CPI cools - BLS;" in line for line in lines), lines


def test_a_dict_is_never_read_through_its_attributes():
    item = normalize_research_item({"title": "Only a title", "url": "https://example.org/a"})
    assert item.values == {}
    assert not callable(item.source.publisher)
    assert "method" not in str(item.source.publisher)


def test_a_string_is_never_read_through_its_attributes():
    item = normalize_research_item({"title": "T", "source": "Reuters", "url": "https://example.org/b"})
    assert item.source.publisher == "Reuters"


def test_real_values_still_render():
    cards = [dict(NEWSROOM_CARDS[1], values={"core_cpi_mom": 0.2})]
    context = _context(cards)
    assert "core_cpi_mom" in context
