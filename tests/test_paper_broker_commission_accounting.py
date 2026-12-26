"""Commission is a cash outflow on both sides of the book, never collateral (bd ReEquity-37j.21).

A long entry pays quantity * price + commission and books cost basis of
quantity * price. A short entry must agree: reserve quantity * price, pay the
commission from cash. Then reserve + free cash after the entry is exactly the
pre-trade cash minus one commission, and a flat round trip costs exactly two
commissions whichever direction it was taken in.
"""
from __future__ import annotations

from datetime import datetime

import pytest

from core.PaperBroker import PaperBroker
from core.RiskGuard import TradeIntent

TS = datetime(2026, 1, 2, 14, 30, 0)
COMMISSION = 25.0


def _broker() -> PaperBroker:
    return PaperBroker(starting_cash=100_000.0, commission_per_order=COMMISSION)


def _reserved(broker: PaperBroker) -> float:
    return sum(p.short_margin_reserved for p in broker.positions.values())


def _sell(broker: PaperBroker, qty: float, price: float) -> None:
    broker.submit_order(TradeIntent("AAPL", "SELL", qty), last_price=price, timestamp=TS)


def _buy(broker: PaperBroker, qty: float, price: float) -> None:
    broker.submit_order(TradeIntent("AAPL", "BUY", qty), last_price=price, timestamp=TS)


def test_short_entry_reserve_plus_cash_is_pre_trade_cash_minus_commission():
    broker = _broker()
    pre = broker.cash + _reserved(broker)
    _sell(broker, 10, 100.0)
    assert _reserved(broker) == 1_000.0
    assert broker.cash + _reserved(broker) == pytest.approx(pre - COMMISSION)


def test_adding_to_a_short_holds_the_same_invariant():
    broker = _broker()
    _sell(broker, 10, 100.0)
    pre = broker.cash + _reserved(broker)
    _sell(broker, 5, 120.0)
    assert _reserved(broker) == pytest.approx(1_600.0)
    assert broker.cash + _reserved(broker) == pytest.approx(pre - COMMISSION)


def test_sell_that_flips_long_to_short_charges_one_commission():
    broker = _broker()
    _buy(broker, 10, 100.0)
    pre = broker.cash + _reserved(broker)
    _sell(broker, 30, 100.0)  # closes 10 (proceeds 1,000), opens 20 short (reserve 2,000)
    assert _reserved(broker) == pytest.approx(2_000.0)
    assert broker.cash + _reserved(broker) == pytest.approx(pre + 1_000.0 - COMMISSION)


def test_flat_round_trip_costs_two_commissions_long_or_short():
    long_side = _broker()
    _buy(long_side, 10, 100.0)
    _sell(long_side, 10, 100.0)

    short_side = _broker()
    _sell(short_side, 10, 100.0)
    _buy(short_side, 10, 100.0)

    expected = 100_000.0 - 2 * COMMISSION
    assert long_side.cash == pytest.approx(expected)
    assert short_side.cash == pytest.approx(expected)
    assert _reserved(short_side) == 0.0


def test_short_entry_needs_cash_for_the_commission_too():
    broker = PaperBroker(starting_cash=1_000.0, commission_per_order=COMMISSION)
    with pytest.raises(ValueError):
        _sell(broker, 10, 100.0)  # reserve 1,000 + commission 25 > 1,000
    assert broker.cash == 1_000.0 and _reserved(broker) == 0.0
