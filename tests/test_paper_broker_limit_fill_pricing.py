"""Correctness tests for LIMIT fill pricing in PaperBroker (Live/core/).

These assert the INTENDED contract, decided 2026-12-13 (bd ReEquity-7ti.11): a
triggered LIMIT fills at the slippage-adjusted market price, clamped by the
limit so a fill can never be worse than the limit the holder was promised.

They deliberately live OUTSIDE
``tests/test_paper_broker_and_risk_guard_characterization.py``. That module
carries a module-level ``pytest.mark.characterization``, which marks tests that
pin CURRENT behaviour rather than correct behaviour; a run filtered with
``-m "not characterization"`` would have silently skipped the only tests that
prove this fix works. A correctness test must not inherit that marker.

Determinism: every timestamp is injected (``FROZEN_TS``); no wall clock, no
network, no market data, no randomness.
"""
from __future__ import annotations

from datetime import datetime

import pytest

from core.PaperBroker import PaperBroker
from core.RiskGuard import TradeIntent

# Injected rather than taken from datetime.now().
FROZEN_TS = datetime(2026, 1, 2, 14, 30, 0)


class TestPaperBrokerLimitFillPricing:
    """Direct assertions on ``_get_fill_price``.

    Unlike the rest of this module (which pins current behaviour as goldens),
    these assert the *intended* contract decided 2026-12-13: a triggered LIMIT
    fills at the slippage-adjusted market price, clamped by the limit so the
    fill can never be worse than the limit the holder was promised. Timestamps
    are injected; no wall clock reaches an assertion.
    """

    def test_buy_limit_fills_at_market_better_than_limit(self):
        broker = PaperBroker(starting_cash=100_000.0, slippage_bps=50.0)
        order = broker.submit_order(
            TradeIntent("AAPL", "BUY", 10, order_type="LIMIT", limit_price=110.0),
            last_price=100.0,
            timestamp=FROZEN_TS,
        )
        assert order.status == "FILLED"
        assert order.fill_price is not None  # narrows Optional[float] for the comparisons below
        # 100.0 * (1 + 50/10_000) = 100.5, well under the 110 limit.
        assert order.fill_price == pytest.approx(100.5), (
            f"BUY limit 110 with market at 100 should fill near the market, "
            f"not at the limit; got {order.fill_price}"
        )
        assert order.fill_price < 110.0, "fill must be strictly better than the limit"
        assert broker.fills[-1].price == pytest.approx(100.5)

    def test_sell_limit_fills_at_market_better_than_limit(self):
        broker = PaperBroker(starting_cash=100_000.0, slippage_bps=50.0)
        order = broker.submit_order(
            TradeIntent("AAPL", "SELL", 10, order_type="LIMIT", limit_price=90.0),
            last_price=100.0,
            timestamp=FROZEN_TS,
        )
        assert order.status == "FILLED"
        assert order.fill_price is not None  # narrows Optional[float] for the comparisons below
        # 100.0 * (1 - 50/10_000) = 99.5, well above the 90 limit.
        assert order.fill_price == pytest.approx(99.5), (
            f"SELL limit 90 with market at 100 should fill near the market, "
            f"not at the limit; got {order.fill_price}"
        )
        assert order.fill_price > 90.0, "fill must be strictly better than the limit"
        assert broker.fills[-1].price == pytest.approx(99.5)

    def test_buy_limit_fill_is_clamped_at_the_limit(self):
        """Slippage must never push a BUY fill ABOVE its limit.

        Market 99.9 with 20bps slippage is 100.0998, which is worse than the
        100 limit. The limit is a guarantee, so the fill is capped at 100.
        Do not "simplify" the ``min()`` away: this is the case it exists for.
        """
        broker = PaperBroker(starting_cash=100_000.0, slippage_bps=20.0)
        order = broker.submit_order(
            TradeIntent("AAPL", "BUY", 10, order_type="LIMIT", limit_price=100.0),
            last_price=99.9,
            timestamp=FROZEN_TS,
        )
        assert order.status == "FILLED"
        assert order.fill_price is not None  # narrows Optional[float] for the comparisons below
        assert order.fill_price == pytest.approx(100.0), (
            f"BUY fill must be clamped at the 100 limit, not the slipped "
            f"99.9*1.002 = 100.0998; got {order.fill_price}"
        )
        assert order.fill_price <= 100.0, "a BUY limit must never fill above its limit"
        assert broker.fills[-1].price <= 100.0

    def test_sell_limit_fill_is_clamped_at_the_limit(self):
        """Mirror case: slippage must never drag a SELL fill BELOW its limit.

        Market 100.1 with 20bps slippage is 99.8998, below the 100 limit, so
        the fill is floored at 100. This is what the ``max()`` is for.
        """
        broker = PaperBroker(starting_cash=100_000.0, slippage_bps=20.0)
        order = broker.submit_order(
            TradeIntent("AAPL", "SELL", 10, order_type="LIMIT", limit_price=100.0),
            last_price=100.1,
            timestamp=FROZEN_TS,
        )
        assert order.status == "FILLED"
        assert order.fill_price is not None  # narrows Optional[float] for the comparisons below
        assert order.fill_price == pytest.approx(100.0), (
            f"SELL fill must be clamped at the 100 limit, not the slipped "
            f"100.1*0.998 = 99.8998; got {order.fill_price}"
        )
        assert order.fill_price >= 100.0, "a SELL limit must never fill below its limit"
        assert broker.fills[-1].price >= 100.0

    @pytest.mark.parametrize(
        "side,limit_price,last_price",
        [("BUY", 90.0, 100.0), ("SELL", 110.0, 100.0)],
    )
    def test_untriggered_limit_does_not_fill(self, side, limit_price, last_price):
        """Regression guard: an untriggered LIMIT still never fills."""
        broker = PaperBroker(starting_cash=100_000.0, slippage_bps=50.0)
        order = broker.submit_order(
            TradeIntent("AAPL", side, 10, order_type="LIMIT", limit_price=limit_price),
            last_price=last_price,
            timestamp=FROZEN_TS,
        )
        assert broker._get_fill_price(order, last_price) is None
        assert order.status == "SUBMITTED"
        assert order.fill_price is None
        assert broker.fills == []
        assert broker.cash == pytest.approx(100_000.0)

    @pytest.mark.parametrize(
        "side,expected",
        [("BUY", 100.5), ("SELL", 99.5)],
    )
    def test_market_path_is_unchanged(self, side, expected):
        """Regression guard: MARKET still fills at the slipped market price."""
        broker = PaperBroker(starting_cash=100_000.0, slippage_bps=50.0)
        order = broker.submit_order(
            TradeIntent("AAPL", side, 10), last_price=100.0, timestamp=FROZEN_TS
        )
        assert order.status == "FILLED"
        assert order.fill_price is not None  # narrows Optional[float] for the comparisons below
        assert order.fill_price == pytest.approx(expected), (
            f"MARKET {side} at 100 with 50bps should fill at {expected}; "
            f"got {order.fill_price}"
        )

    def test_both_paths_use_the_same_slippage_helper(self):
        """One helper, two call sites: slippage is no longer MARKET-only.

        With slippage configured, a triggered LIMIT and a MARKET order on the
        same market price pay the same friction when the limit does not bind.
        """
        market_broker = PaperBroker(starting_cash=100_000.0, slippage_bps=50.0)
        limit_broker = PaperBroker(starting_cash=100_000.0, slippage_bps=50.0)
        market = market_broker.submit_order(
            TradeIntent("AAPL", "BUY", 10), last_price=100.0, timestamp=FROZEN_TS
        )
        limit = limit_broker.submit_order(
            TradeIntent("AAPL", "BUY", 10, order_type="LIMIT", limit_price=1_000.0),
            last_price=100.0,
            timestamp=FROZEN_TS,
        )
        assert limit.fill_price == pytest.approx(market.fill_price), (
            f"LIMIT fill {limit.fill_price} is frictionless next to MARKET "
            f"fill {market.fill_price}"
        )