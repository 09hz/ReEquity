"""An SEC companyfacts brief card with no ticker field takes it from the title.

bd ReEquity-tus. ``_sec_companyfacts_card_markdown`` falls back to a
``(TICKER)`` in the title when the row carries no ticker/symbol. That branch
called ``re.search`` in a module that never imported ``re``, so any such row
raised NameError out of ``_brief_markdown`` -- and with it out of the Add
Selected, Approve Recommendations and Export Markdown callbacks.
"""

from __future__ import annotations

from services.research.newsroom_callbacks import (
    _brief_markdown,
    _sec_companyfacts_card_markdown,
)

ROW = {
    "source": "SEC EDGAR companyfacts",
    "kind": "sec-companyfacts",
    "title": "Apple Inc. (AAPL) Revenues",
    "url": "https://data.sec.gov/api/xbrl/companyfacts/CIK0000320193.json",
    "metric": "Revenues",
    "latest_value": 391035000000,
    "unit": "USD",
    "period_end": "2024-09-28",
}


def test_card_without_ticker_renders_the_ticker_in_the_title():
    card = _sec_companyfacts_card_markdown(dict(ROW), 1)

    assert "- Ticker: AAPL" in card
    assert "SEC companyfacts: AAPL Revenues" in card


def test_brief_containing_such_a_card_renders(monkeypatch):
    # _brief_markdown also writes router diagnostics under Live/data; keep the
    # test from touching the real tree.
    from services.ai.tool_router import legacy_bridge

    monkeypatch.setattr(
        legacy_bridge,
        "write_router_packet_diagnostics_from_legacy_brief",
        lambda *args, **kwargs: None,
    )

    brief = _brief_markdown([dict(ROW)])

    assert "- Ticker: AAPL" in brief


def test_an_explicit_ticker_still_wins_over_the_title():
    card = _sec_companyfacts_card_markdown({**ROW, "ticker": "MSFT"}, 1)

    assert "- Ticker: MSFT" in card
