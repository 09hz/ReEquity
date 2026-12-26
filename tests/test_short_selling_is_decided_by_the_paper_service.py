"""Shorting is decided where positions are known, not by RiskGuard (bd ReEquity-37j.14).

RiskGuard sees one intent and no position book, so it cannot tell a short entry
from a long close. It used to carry an ``allow_short`` flag whose only branch
was ``pass``; the flag is gone, and the Allow Shorts decision lives in
PaperTradingService alone.
"""
from __future__ import annotations

from datetime import datetime

import pytest

from core.PaperBroker import PaperBroker
from core.RiskGuard import RiskGuard, TradeIntent
from services.paper_trading_service import PaperTradingService

TS = datetime(2026, 1, 2, 14, 30, 0)


def _short_sell() -> TradeIntent:
    return TradeIntent(symbol="AAPL", side="SELL", quantity=5, source="manual_short")


def test_risk_guard_offers_no_short_setting_that_would_do_nothing():
    with pytest.raises(TypeError):
        RiskGuard(allow_short=False)


def test_short_sell_is_rejected_when_shorts_are_not_allowed():
    service = PaperTradingService(broker=PaperBroker(starting_cash=10_000.0))
    decision, order = service.submit_intent(_short_sell(), last_price=100.0, timestamp=TS, allow_short=False)
    assert decision.approved is False
    assert order is None
    assert service.broker.get_position_quantity("AAPL") == 0.0


def test_short_sell_opens_a_short_when_shorts_are_allowed():
    service = PaperTradingService(broker=PaperBroker(starting_cash=10_000.0))
    decision, order = service.submit_intent(_short_sell(), last_price=100.0, timestamp=TS, allow_short=True)
    assert decision.approved is True, decision.message
    assert order is not None and order.status == "FILLED"
    assert service.broker.get_position_quantity("AAPL") == -5.0


class _CountingGuard(RiskGuard):
    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        self.calls = 0

    def validate(self, *args, **kwargs):
        self.calls += 1
        return super().validate(*args, **kwargs)


def test_the_service_consults_the_guard_exactly_once_per_order():
    # The service once called validate() with kwargs RiskGuard never accepted,
    # caught the TypeError and called again -- so every order hit the guard
    # twice and any genuine TypeError inside it was silently retried.
    guard = _CountingGuard()
    service = PaperTradingService(broker=PaperBroker(starting_cash=10_000.0), risk_guard=guard)
    decision, _ = service.market_buy("AAPL", 5, last_price=100.0)
    assert decision.approved is True, decision.message
    assert guard.calls == 1
