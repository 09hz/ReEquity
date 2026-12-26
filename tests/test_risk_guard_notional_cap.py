"""RiskGuard's notional cap bounds what an order can actually pay (bd ReEquity-37j.15).

A LIMIT order's limit, not the last trade, is what bounds its fill price, so the
cap must be computed on it. Otherwise a far-from-market LIMIT order either
bypasses the cap entirely or is rejected while well inside it.
"""
from __future__ import annotations

from core.RiskGuard import RiskGuard, TradeIntent


def _limit(side: str, quantity: float, limit_price: float) -> TradeIntent:
    return TradeIntent(symbol="AAPL", side=side, quantity=quantity, order_type="LIMIT", limit_price=limit_price)


def test_limit_buy_priced_above_the_cap_is_rejected_even_when_the_market_is_cheap():
    guard = RiskGuard(max_notional=1_000.0)
    decision = guard.validate(_limit("BUY", 10, 10_000.0), last_price=50.0)
    assert decision.approved is False
    assert "$100,000.00" in decision.message


def test_limit_buy_priced_inside_the_cap_is_approved_even_when_the_market_is_rich():
    guard = RiskGuard(max_notional=1_000.0)
    decision = guard.validate(_limit("BUY", 10, 1.0), last_price=5_000.0)
    assert decision.approved is True


def test_limit_sell_through_the_market_is_capped_on_the_market_price():
    # last 500 >= limit 1: the order fills now, near 500, so 10 shares is ~$5,000.
    guard = RiskGuard(max_notional=1_000.0)
    decision = guard.validate(_limit("SELL", 10, 1.0), last_price=500.0)
    assert decision.approved is False
    assert "$5,000.00" in decision.message


def test_limit_sell_above_the_market_is_capped_on_its_limit():
    # last 50 < limit 500: it can only ever fill at 500 or better.
    guard = RiskGuard(max_notional=1_000.0)
    decision = guard.validate(_limit("SELL", 10, 500.0), last_price=50.0)
    assert decision.approved is False
    assert "$5,000.00" in decision.message


def test_market_order_is_capped_on_the_last_price():
    guard = RiskGuard(max_notional=1_000.0)
    inside = guard.validate(TradeIntent(symbol="AAPL", side="BUY", quantity=10), last_price=100.0)
    outside = guard.validate(TradeIntent(symbol="AAPL", side="BUY", quantity=10), last_price=100.01)
    assert inside.approved is True
    assert outside.approved is False
