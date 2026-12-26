"""Starting cash and cash move together (bd ReEquity-37j.16).

Every return metric reads (equity - starting_cash) / starting_cash. Changing
the baseline without the balance fabricates a gain or loss no trade explains,
so setting starting cash always resets the account to it.
"""
from __future__ import annotations

from datetime import datetime

import pytest

from core.PaperBroker import PaperBroker
from core.RiskGuard import TradeIntent
from services.paper_trading_service import PaperTradingService

TS = datetime(2026, 1, 2, 14, 30, 0)


def _traded_broker() -> PaperBroker:
    broker = PaperBroker(starting_cash=10_000.0, commission_per_order=1.0)
    broker.submit_order(TradeIntent("AAPL", "BUY", 10), last_price=100.0, timestamp=TS)
    return broker


def test_new_baseline_leaves_equity_equal_to_starting_cash():
    broker = _traded_broker()
    broker.set_starting_cash(1_000_000.0)
    summary = broker.summary()
    assert summary["starting_cash"] == 1_000_000.0
    assert summary["cash"] == 1_000_000.0
    assert summary["equity"] == summary["starting_cash"]
    assert broker.positions == {} and broker.orders == [] and broker.fills == []


def test_broker_has_no_mode_that_changes_the_baseline_alone():
    with pytest.raises(TypeError):
        PaperBroker().set_starting_cash(50_000.0, reset_account=False)


def test_service_has_no_mode_that_changes_the_baseline_alone_and_changes_nothing():
    # Replaced the ValueError assertion deliberately (bd ReEquity-37j.22): the
    # reset_account keyword it guarded no longer exists.
    service = PaperTradingService(broker=_traded_broker())
    before = (service.broker.starting_cash, service.broker.cash, len(service.broker.fills))
    with pytest.raises(TypeError):
        service.set_starting_cash(1_000_000.0, reset_account=False)
    assert (service.broker.starting_cash, service.broker.cash, len(service.broker.fills)) == before


def test_service_resets_the_account_to_the_new_baseline():
    service = PaperTradingService(broker=_traded_broker())
    assert service.set_starting_cash(25_000.0) == 25_000.0
    assert service.broker.cash == 25_000.0
    assert service.broker.get_position_quantity("AAPL") == 0.0
