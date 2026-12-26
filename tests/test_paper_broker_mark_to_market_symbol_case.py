"""Mark-to-market matches price keys the way positions are keyed (bd ReEquity-37j.17).

Positions are stored under upper+stripped symbols. A price dict from a source
that yields lowercase or padded tickers must still mark them, rather than
silently valuing them at average cost.
"""
from __future__ import annotations

from datetime import datetime

from core.PaperBroker import PaperBroker
from core.RiskGuard import TradeIntent

TS = datetime(2026, 1, 2, 14, 30, 0)


def _book() -> PaperBroker:
    broker = PaperBroker(starting_cash=100_000.0)
    broker.submit_order(TradeIntent("AAPL", "BUY", 10), last_price=100.0, timestamp=TS)
    broker.submit_order(TradeIntent("MSFT", "SELL", 5), last_price=200.0, timestamp=TS)
    return broker


def test_lowercase_and_padded_price_keys_mark_the_positions():
    broker = _book()
    canonical = broker.mark_to_market_value({"AAPL": 150.0, "MSFT": 180.0})
    assert broker.mark_to_market_value({"aapl": 150.0, " msft ": 180.0}) == canonical
    # cash 98,000 + long 1,500 + short reserve 1,000 + short gain 100
    assert canonical == 100_600.0


def test_summary_equity_uses_lowercase_price_keys():
    broker = _book()
    assert broker.summary({"aapl": 150.0})["equity"] == broker.summary({"AAPL": 150.0})["equity"]


def test_a_symbol_with_no_price_still_falls_back_to_average_cost():
    broker = _book()
    assert broker.mark_to_market_value({}) == 100_000.0
