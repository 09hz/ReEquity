"""Characterization tests for PaperBroker and RiskGuard (Live/core/).

THESE ARE NOT CORRECTNESS TESTS. Same contract as
``tests/test_core_characterization.py``: they lock in what the code CURRENTLY
does so a later rework surfaces every behaviour change as a reviewable diff.
Where the captured behaviour looks wrong, the snapshot still records it and a
docstring says so — do not "fix" the golden.

Determinism: every timestamp is injected (``FROZEN_TS``), so nothing from the
wall clock reaches a golden file. No network, no market data, no randomness.
"""
from __future__ import annotations

from datetime import datetime

import pandas as pd
import pytest

from core.PaperBroker import PaperBroker, PaperFill, PaperOrder, PaperPosition
from core.RiskGuard import RiskDecision, RiskGuard, TradeIntent

pytestmark = pytest.mark.characterization

# Injected rather than taken from datetime.now() so goldens stay stable.
FROZEN_TS = datetime(2026, 1, 2, 14, 30, 0)
LATER_TS = datetime(2026, 1, 2, 15, 45, 0)


def _round(value):
    """Round floats recursively; leave everything else alone."""
    if isinstance(value, bool):
        return value
    if isinstance(value, float):
        return round(value, 6)
    if isinstance(value, dict):
        return {k: _round(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_round(v) for v in value]
    return value


def _order_dict(order: PaperOrder) -> dict:
    return _round({
        "order_id": order.order_id,
        "symbol": order.symbol,
        "side": order.side,
        "quantity": order.quantity,
        "order_type": order.order_type,
        "status": order.status,
        "submitted_at": str(order.submitted_at),
        "filled_at": str(order.filled_at) if order.filled_at is not None else None,
        "limit_price": order.limit_price,
        "fill_price": order.fill_price,
        "reason": order.reason,
        "source": order.source,
    })


def _position_dict(pos: PaperPosition) -> dict:
    return _round({
        "symbol": pos.symbol,
        "quantity": pos.quantity,
        "avg_price": pos.avg_price,
        "realized_pnl": pos.realized_pnl,
        "short_margin_reserved": pos.short_margin_reserved,
    })


def _fill_dict(fill: PaperFill) -> dict:
    return _round({
        "order_id": fill.order_id,
        "symbol": fill.symbol,
        "side": fill.side,
        "quantity": fill.quantity,
        "price": fill.price,
        "timestamp": str(fill.timestamp),
        "realized_pnl": fill.realized_pnl,
        "reason": fill.reason,
        "source": fill.source,
    })


def _broker_state(broker: PaperBroker, prices: dict | None = None) -> dict:
    """Full observable state of a broker, in one stable shape."""
    return {
        "cash": round(float(broker.cash), 6),
        "starting_cash": round(float(broker.starting_cash), 6),
        "next_order_id": broker._next_order_id,
        "positions": {s: _position_dict(p) for s, p in sorted(broker.positions.items())},
        "orders": [_order_dict(o) for o in broker.orders],
        "fills": [_fill_dict(f) for f in broker.fills],
        "summary": _round(broker.summary(prices)),
    }


def _decision_dict(decision: RiskDecision) -> dict:
    intent = decision.intent
    return _round({
        "approved": decision.approved,
        "message": decision.message,
        "intent": None if intent is None else {
            "symbol": intent.symbol,
            "side": intent.side,
            "quantity": intent.quantity,
            "order_type": intent.order_type,
            "limit_price": intent.limit_price,
            "reason": intent.reason,
            "source": intent.source,
        },
    })


def _df_shape(df: pd.DataFrame) -> dict:
    return {
        "columns": list(df.columns),
        "row_count": int(len(df)),
        "records": _round([
            {k: (str(v) if isinstance(v, (pd.Timestamp, datetime)) else v) for k, v in row.items()}
            for row in df.to_dict("records")
        ]),
    }


# --------------------------------------------------------------------------
# RiskGuard
# --------------------------------------------------------------------------
class TestRiskGuardDefaults:
    def test_constructor_defaults(self, golden):
        guard = RiskGuard()
        golden("risk_guard_constructor_defaults", {
            "allowed_symbols": guard.allowed_symbols,
            "max_quantity": guard.max_quantity,
            "max_notional": guard.max_notional,
            "allow_short": guard.allow_short,
            "live_trading_enabled": guard.live_trading_enabled,
        })

    def test_constructor_coerces_types(self, golden):
        """Numeric limits are floated and the flags are bool()-coerced."""
        guard = RiskGuard(
            allowed_symbols={"AAPL", "MSFT"},
            max_quantity="50",
            max_notional=1,
            allow_short="yes",
            live_trading_enabled=1,
        )
        golden("risk_guard_constructor_coercion", {
            "allowed_symbols": sorted(guard.allowed_symbols),
            "max_quantity": guard.max_quantity,
            "max_notional": guard.max_notional,
            "allow_short": guard.allow_short,
            "live_trading_enabled": guard.live_trading_enabled,
        })


class TestRiskGuardValidate:
    def test_approved_market_order(self, golden):
        guard = RiskGuard()
        decision = guard.validate(
            TradeIntent(symbol=" aapl ", side="buy", quantity=10, reason=" entry ", source="ui"),
            last_price=100.0,
        )
        golden("risk_guard_approved_market", _decision_dict(decision))

    def test_approved_limit_order(self, golden):
        guard = RiskGuard()
        decision = guard.validate(
            TradeIntent(symbol="AAPL", side="SELL", quantity=5, order_type="limit", limit_price="99.5"),
            last_price=100.0,
        )
        golden("risk_guard_approved_limit", _decision_dict(decision))

    @pytest.mark.parametrize(
        "name,intent,last_price,mode,guard_kwargs",
        [
            ("none_intent", None, 100.0, "simulated", {}),
            ("missing_symbol", TradeIntent(symbol="", side="BUY", quantity=1), 100.0, "simulated", {}),
            ("symbol_none", TradeIntent(symbol=None, side="BUY", quantity=1), 100.0, "simulated", {}),
            ("symbol_not_allowed", TradeIntent(symbol="TSLA", side="BUY", quantity=1), 100.0,
             "simulated", {"allowed_symbols": {"AAPL"}}),
            ("bad_side", TradeIntent(symbol="AAPL", side="HOLD", quantity=1), 100.0, "simulated", {}),
            ("empty_side", TradeIntent(symbol="AAPL", side="", quantity=1), 100.0, "simulated", {}),
            ("non_numeric_quantity", TradeIntent(symbol="AAPL", side="BUY", quantity="abc"), 100.0,
             "simulated", {}),
            ("zero_quantity", TradeIntent(symbol="AAPL", side="BUY", quantity=0), 100.0, "simulated", {}),
            ("negative_quantity", TradeIntent(symbol="AAPL", side="BUY", quantity=-5), 100.0,
             "simulated", {}),
            ("quantity_over_max", TradeIntent(symbol="AAPL", side="BUY", quantity=1001), 1.0,
             "simulated", {}),
            ("bad_order_type", TradeIntent(symbol="AAPL", side="BUY", quantity=1, order_type="STOP"),
             100.0, "simulated", {}),
            ("limit_without_price",
             TradeIntent(symbol="AAPL", side="BUY", quantity=1, order_type="LIMIT"), 100.0,
             "simulated", {}),
            ("no_last_price", TradeIntent(symbol="AAPL", side="BUY", quantity=1), None, "simulated", {}),
            ("notional_over_max", TradeIntent(symbol="AAPL", side="BUY", quantity=100), 1000.0,
             "simulated", {}),
            ("live_mode_disabled", TradeIntent(symbol="AAPL", side="BUY", quantity=1), 100.0, "live", {}),
            ("live_mode_enabled", TradeIntent(symbol="AAPL", side="BUY", quantity=1), 100.0, "live",
             {"live_trading_enabled": True}),
            ("unknown_mode_passes", TradeIntent(symbol="AAPL", side="BUY", quantity=1), 100.0,
             "whatever", {}),
        ],
    )
    def test_validate_branches(self, golden, name, intent, last_price, mode, guard_kwargs):
        """Every rejection branch and its exact message text.

        Note ``unknown_mode_passes``: only the literal string ``"live"`` is
        gated, so any other mode value bypasses the live-trading switch.
        """
        guard = RiskGuard(**guard_kwargs)
        decision = guard.validate(intent, last_price=last_price, mode=mode)
        golden(f"risk_guard_validate_{name}", _decision_dict(decision))

    def test_short_sell_approved_even_when_allow_short_false(self, golden):
        """SUSPECTED DEFECT, pinned deliberately.

        ``RiskGuard.validate`` has an ``if side == "SELL" and not
        self.allow_short:`` branch whose body is ``pass`` (RiskGuard.py:62-65),
        so ``allow_short`` has no effect on any decision. A SELL is approved
        identically with the flag on or off. Captured, not fixed.
        """
        intent = TradeIntent(symbol="AAPL", side="SELL", quantity=10)
        blocked = RiskGuard(allow_short=False).validate(intent, last_price=100.0)
        allowed = RiskGuard(allow_short=True).validate(intent, last_price=100.0)
        golden("risk_guard_allow_short_has_no_effect", {
            "allow_short_false": _decision_dict(blocked),
            "allow_short_true": _decision_dict(allowed),
            "decisions_identical": _decision_dict(blocked) == _decision_dict(allowed),
        })

    def test_notional_check_ignores_limit_price(self, golden):
        """SUSPECTED DEFECT, pinned: notional uses last_price, never limit_price.

        A LIMIT order priced far from the market is sized against
        ``quantity * last_price`` (RiskGuard.py:87), so the limit price is
        ignored by the notional cap in both directions.
        """
        guard = RiskGuard(max_notional=1_000.0)
        cheap_market_rich_limit = guard.validate(
            TradeIntent(symbol="AAPL", side="BUY", quantity=10, order_type="LIMIT", limit_price=10_000.0),
            last_price=50.0,
        )
        rich_market_cheap_limit = guard.validate(
            TradeIntent(symbol="AAPL", side="BUY", quantity=10, order_type="LIMIT", limit_price=1.0),
            last_price=5_000.0,
        )
        golden("risk_guard_notional_ignores_limit_price", {
            "limit_10000_last_50": _decision_dict(cheap_market_rich_limit),
            "limit_1_last_5000": _decision_dict(rich_market_cheap_limit),
        })

    def test_boundary_values_are_inclusive(self, golden):
        """Limits use strict ``>``, so exactly-at-the-limit orders are approved."""
        guard = RiskGuard(max_quantity=10, max_notional=1_000.0)
        at_limit = guard.validate(TradeIntent(symbol="AAPL", side="BUY", quantity=10), last_price=100.0)
        over_qty = guard.validate(TradeIntent(symbol="AAPL", side="BUY", quantity=11), last_price=1.0)
        over_notional = guard.validate(
            TradeIntent(symbol="AAPL", side="BUY", quantity=10), last_price=100.01
        )
        golden("risk_guard_limit_boundaries", {
            "quantity_10_notional_1000": _decision_dict(at_limit),
            "quantity_11": _decision_dict(over_qty),
            "notional_1000_point_1": _decision_dict(over_notional),
        })

    def test_empty_allowed_symbols_set_rejects_everything(self, golden):
        """An empty set is NOT the same as None: it blocks every symbol."""
        guard = RiskGuard(allowed_symbols=set())
        decision = guard.validate(TradeIntent(symbol="AAPL", side="BUY", quantity=1), last_price=100.0)
        golden("risk_guard_empty_allowed_symbols", _decision_dict(decision))


# --------------------------------------------------------------------------
# PaperBroker
# --------------------------------------------------------------------------
class TestPaperBrokerLifecycle:
    def test_fresh_broker_state(self, golden):
        golden("paper_broker_fresh_state", _broker_state(PaperBroker()))

    def test_constructor_arguments(self, golden):
        broker = PaperBroker(starting_cash="5000", commission_per_order=1, slippage_bps="10")
        golden("paper_broker_constructor_coercion", {
            "starting_cash": broker.starting_cash,
            "cash": broker.cash,
            "commission_per_order": broker.commission_per_order,
            "slippage_bps": broker.slippage_bps,
            **_broker_state(broker),
        })

    def test_reset_clears_everything(self, golden):
        broker = PaperBroker(starting_cash=10_000.0)
        broker.submit_order(TradeIntent("AAPL", "BUY", 10), last_price=100.0, timestamp=FROZEN_TS)
        before = _broker_state(broker, {"AAPL": 100.0})
        broker.reset()
        golden("paper_broker_reset", {
            "before_reset": before,
            "after_reset": _broker_state(broker, {"AAPL": 100.0}),
        })

    def test_set_starting_cash_resets_by_default(self, golden):
        broker = PaperBroker(starting_cash=10_000.0)
        broker.submit_order(TradeIntent("AAPL", "BUY", 10), last_price=100.0, timestamp=FROZEN_TS)
        returned = broker.set_starting_cash(50_000.0)
        golden("paper_broker_set_starting_cash_reset", {
            "returned": returned,
            **_broker_state(broker),
        })

    def test_set_starting_cash_without_reset_desyncs_cash(self, golden):
        """SUSPECTED DEFECT, pinned: ``reset_account=False`` leaves cash stale.

        ``set_starting_cash(value, reset_account=False)`` updates
        ``starting_cash`` but not ``cash`` (PaperBroker.py:96-98), so a broker
        with no trades reports a starting cash it does not hold and equity that
        disagrees with it.
        """
        broker = PaperBroker(starting_cash=10_000.0)
        broker.set_starting_cash(1_000_000.0, reset_account=False)
        golden("paper_broker_set_starting_cash_no_reset", _broker_state(broker))

    @pytest.mark.parametrize(
        "name,value",
        [("zero", 0), ("negative", -1.0), ("nan", float("nan")), ("inf", float("inf")),
         ("non_numeric", "abc"), ("none", None)],
    )
    def test_set_starting_cash_rejects(self, golden, name, value):
        broker = PaperBroker(starting_cash=10_000.0)
        with pytest.raises(ValueError) as excinfo:
            broker.set_starting_cash(value)
        golden(f"paper_broker_set_starting_cash_reject_{name}", {
            "error": str(excinfo.value),
            "starting_cash_after": broker.starting_cash,
            "cash_after": broker.cash,
        })

    def test_get_position_quantity(self, golden):
        broker = PaperBroker(starting_cash=100_000.0)
        broker.submit_order(TradeIntent("aapl", "BUY", 7), last_price=100.0, timestamp=FROZEN_TS)
        golden("paper_broker_get_position_quantity", {
            "upper": broker.get_position_quantity("AAPL"),
            "lower": broker.get_position_quantity("aapl"),
            "padded": broker.get_position_quantity("  aapl  "),
            "unknown": broker.get_position_quantity("MSFT"),
            "empty_string": broker.get_position_quantity(""),
            "none": broker.get_position_quantity(None),
        })


class TestPaperBrokerFills:
    def test_market_buy_fills_with_slippage(self, golden):
        broker = PaperBroker(starting_cash=100_000.0, commission_per_order=1.5, slippage_bps=10.0)
        order = broker.submit_order(
            TradeIntent("AAPL", "BUY", 10, reason="entry", source="strategy"),
            last_price=100.0,
            timestamp=FROZEN_TS,
        )
        golden("paper_broker_market_buy", {
            "order": _order_dict(order),
            **_broker_state(broker, {"AAPL": 100.0}),
        })

    def test_market_sell_opens_short_with_slippage(self, golden):
        broker = PaperBroker(starting_cash=100_000.0, commission_per_order=1.5, slippage_bps=10.0)
        order = broker.submit_order(
            TradeIntent("AAPL", "SELL", 10), last_price=100.0, timestamp=FROZEN_TS
        )
        golden("paper_broker_market_sell_opens_short", {
            "order": _order_dict(order),
            **_broker_state(broker, {"AAPL": 100.0}),
        })

    def test_limit_buy_not_triggered_stays_submitted(self, golden):
        """An untriggered LIMIT order stays SUBMITTED forever; no fill, no cash move."""
        broker = PaperBroker(starting_cash=100_000.0)
        order = broker.submit_order(
            TradeIntent("AAPL", "BUY", 10, order_type="LIMIT", limit_price=90.0),
            last_price=100.0,
            timestamp=FROZEN_TS,
        )
        golden("paper_broker_limit_buy_untriggered", {
            "order": _order_dict(order),
            **_broker_state(broker, {"AAPL": 100.0}),
        })

    def test_limit_buy_fills_at_slippage_adjusted_market_price(self, golden):
        """A BUY limit crossed through by the market keeps the better price.

        The market price (slippage-adjusted) is below the limit here, so the
        fill is strictly better than the limit. Behaviour asserted directly in
        ``TestPaperBrokerLimitFillPricing``; this golden captures the whole
        resulting account state.
        """
        broker = PaperBroker(starting_cash=100_000.0, slippage_bps=50.0)
        order = broker.submit_order(
            TradeIntent("AAPL", "BUY", 10, order_type="LIMIT", limit_price=110.0),
            last_price=100.0,
            timestamp=FROZEN_TS,
        )
        golden("paper_broker_limit_buy_fills_at_market", {
            "order": _order_dict(order),
            **_broker_state(broker, {"AAPL": 100.0}),
        })

    def test_limit_sell_fills_at_slippage_adjusted_market_price(self, golden):
        broker = PaperBroker(starting_cash=100_000.0, slippage_bps=50.0)
        order = broker.submit_order(
            TradeIntent("AAPL", "SELL", 10, order_type="LIMIT", limit_price=90.0),
            last_price=100.0,
            timestamp=FROZEN_TS,
        )
        golden("paper_broker_limit_sell_fills_at_market", {
            "order": _order_dict(order),
            **_broker_state(broker, {"AAPL": 100.0}),
        })

    def test_unsupported_order_type_never_fills(self, golden):
        """``_get_fill_price`` returns None for anything but MARKET/LIMIT."""
        broker = PaperBroker(starting_cash=100_000.0)
        order = broker.submit_order(
            TradeIntent("AAPL", "BUY", 10, order_type="STOP"), last_price=100.0, timestamp=FROZEN_TS
        )
        golden("paper_broker_unsupported_order_type", {
            "order": _order_dict(order),
            **_broker_state(broker, {"AAPL": 100.0}),
        })

    def test_default_timestamp_comes_from_clock(self):
        """No golden here on purpose: ``datetime.now()`` is not snapshottable.

        Asserted structurally instead — submitted_at and filled_at are the SAME
        object, i.e. one clock read is shared by the order and its fill.
        """
        broker = PaperBroker(starting_cash=100_000.0)
        order = broker.submit_order(TradeIntent("AAPL", "BUY", 1), last_price=100.0)
        assert isinstance(order.submitted_at, datetime)
        assert order.filled_at is order.submitted_at
        assert broker.fills[-1].timestamp is order.submitted_at


class TestPaperBrokerRejections:
    def test_zero_quantity_raises_and_marks_order_rejected(self, golden):
        """A zero-quantity order raises out of submit_order but is still recorded.

        The order object is appended BEFORE the fill attempt and the order id
        counter has already advanced, so a rejected order consumes an id.
        """
        broker = PaperBroker(starting_cash=100_000.0)
        with pytest.raises(ValueError) as excinfo:
            broker.submit_order(TradeIntent("AAPL", "BUY", 0), last_price=100.0, timestamp=FROZEN_TS)
        golden("paper_broker_zero_quantity_rejected", {
            "error": str(excinfo.value),
            **_broker_state(broker, {"AAPL": 100.0}),
        })

    def test_negative_quantity_raises(self, golden):
        broker = PaperBroker(starting_cash=100_000.0)
        with pytest.raises(ValueError) as excinfo:
            broker.submit_order(TradeIntent("AAPL", "BUY", -5), last_price=100.0, timestamp=FROZEN_TS)
        golden("paper_broker_negative_quantity_rejected", {
            "error": str(excinfo.value),
            **_broker_state(broker, {"AAPL": 100.0}),
        })

    def test_unsupported_side_raises(self, golden):
        broker = PaperBroker(starting_cash=100_000.0)
        with pytest.raises(ValueError) as excinfo:
            broker.submit_order(TradeIntent("AAPL", "HOLD", 5), last_price=100.0, timestamp=FROZEN_TS)
        golden("paper_broker_unsupported_side_rejected", {
            "error": str(excinfo.value),
            **_broker_state(broker, {"AAPL": 100.0}),
        })

    def test_insufficient_cash_on_long_entry(self, golden):
        """Cash check includes commission; nothing is mutated before it fires."""
        broker = PaperBroker(starting_cash=1_000.0, commission_per_order=5.0)
        with pytest.raises(ValueError) as excinfo:
            broker.submit_order(TradeIntent("AAPL", "BUY", 10), last_price=100.0, timestamp=FROZEN_TS)
        golden("paper_broker_insufficient_cash_long", {
            "error": str(excinfo.value),
            **_broker_state(broker, {"AAPL": 100.0}),
        })

    def test_insufficient_cash_on_short_entry(self, golden):
        broker = PaperBroker(starting_cash=500.0, commission_per_order=5.0)
        with pytest.raises(ValueError) as excinfo:
            broker.submit_order(TradeIntent("AAPL", "SELL", 10), last_price=100.0, timestamp=FROZEN_TS)
        golden("paper_broker_insufficient_cash_short", {
            "error": str(excinfo.value),
            **_broker_state(broker, {"AAPL": 100.0}),
        })

    def test_rejected_cover_then_long_is_atomic(self, golden):
        """A rejected BUY-while-short flip leaves the account exactly as it was.

        BUY-while-short covers the short and then needs cash for the remaining
        long leg. When that second leg is unaffordable the whole order is
        rejected, and because the cash check now runs BEFORE any mutation, the
        cover is never applied: cash, position, realized PnL and the short
        reserve are untouched, the order reads REJECTED and no PaperFill
        exists. Fixed in bd ReEquity-0ih.12; this golden previously pinned the
        half-applied state as a known defect.
        """
        broker = PaperBroker(starting_cash=1_000.0)
        broker.submit_order(TradeIntent("AAPL", "SELL", 5), last_price=100.0, timestamp=FROZEN_TS)
        with pytest.raises(ValueError) as excinfo:
            broker.submit_order(TradeIntent("AAPL", "BUY", 20), last_price=100.0, timestamp=LATER_TS)
        golden("paper_broker_rejected_cover_then_long_is_atomic", {
            "error": str(excinfo.value),
            **_broker_state(broker, {"AAPL": 100.0}),
        })

    def test_rejected_short_leg_is_atomic(self, golden):
        """The mirror case: a rejected SELL-while-long flip changes nothing.

        SELL-while-long closes the long and then needs collateral for the
        remaining short leg. The collateral check runs before the close is
        applied, so a failure leaves the long open, no realized PnL booked and
        no fill recorded. Fixed in bd ReEquity-0ih.12.
        """
        broker = PaperBroker(starting_cash=1_000.0)
        broker.submit_order(TradeIntent("AAPL", "BUY", 10), last_price=100.0, timestamp=FROZEN_TS)
        with pytest.raises(ValueError) as excinfo:
            broker.submit_order(TradeIntent("AAPL", "SELL", 60), last_price=100.0, timestamp=LATER_TS)
        golden("paper_broker_rejected_short_leg_is_atomic", {
            "error": str(excinfo.value),
            **_broker_state(broker, {"AAPL": 100.0}),
        })

    @pytest.mark.parametrize(
        "setup_side, setup_qty, setup_price, flip_side, flip_qty, flip_price, commission",
        [
            # BUY while short: cover is profitable, long leg still unaffordable.
            ("SELL", 5, 100.0, "BUY", 20, 90.0, 5.0),
            # BUY while short: cover is a loss, which shrinks projected cash.
            ("SELL", 5, 100.0, "BUY", 50, 110.0, 5.0),
            # SELL while long: close is profitable, short collateral too large.
            # Setup qty is 9 so the entry itself (905 + 5 commission) is
            # affordable from 1000 — the rejection under test must come from
            # the flip, not from the setup order.
            ("BUY", 9, 100.0, "SELL", 60, 110.0, 5.0),
            # SELL while long: close at a loss.
            ("BUY", 10, 100.0, "SELL", 60, 90.0, 0.0),
        ],
    )
    def test_a_rejected_flip_mutates_no_account_state(
        self, setup_side, setup_qty, setup_price, flip_side, flip_qty, flip_price, commission
    ):
        """Every observable field is byte-identical before and after a rejection.

        This asserts the invariant directly rather than through a golden, so it
        cannot be made to pass by regenerating a file. It is the regression
        guard for bd ReEquity-0ih.12: the old code moved cash, the position,
        both realized-PnL accumulators and the short reserve before discovering
        the order was unaffordable, and rolled none of it back.
        """
        broker = PaperBroker(starting_cash=1_000.0, commission_per_order=commission)
        broker.submit_order(
            TradeIntent("AAPL", setup_side, setup_qty), last_price=setup_price, timestamp=FROZEN_TS
        )

        before = _broker_state(broker, {"AAPL": flip_price})
        fills_before = len(broker.fills)

        with pytest.raises(ValueError):
            broker.submit_order(
                TradeIntent("AAPL", flip_side, flip_qty), last_price=flip_price, timestamp=LATER_TS
            )

        after = _broker_state(broker, {"AAPL": flip_price})

        # A rejected order IS recorded and consumes an order id, so the order
        # log and the order count inside the summary are expected to move.
        # Everything describing the ACCOUNT must not.
        for field in ("cash", "starting_cash", "positions", "fills"):
            assert after[field] == before[field], f"{field} changed on a rejected flip"
        before_summary = {k: v for k, v in before["summary"].items() if k != "orders"}
        after_summary = {k: v for k, v in after["summary"].items() if k != "orders"}
        assert after_summary == before_summary, "summary changed on a rejected flip"
        assert len(broker.fills) == fills_before, "a rejected order wrote a fill"
        assert broker.orders[-1].status == "REJECTED"


class TestPaperBrokerPositionMath:
    def test_averaging_up_a_long(self, golden):
        broker = PaperBroker(starting_cash=100_000.0, commission_per_order=1.0)
        broker.submit_order(TradeIntent("AAPL", "BUY", 10), last_price=100.0, timestamp=FROZEN_TS)
        broker.submit_order(TradeIntent("AAPL", "BUY", 10), last_price=120.0, timestamp=LATER_TS)
        golden("paper_broker_average_up_long", _broker_state(broker, {"AAPL": 130.0}))

    def test_partial_long_close_books_realized_pnl(self, golden):
        broker = PaperBroker(starting_cash=100_000.0, commission_per_order=1.0)
        broker.submit_order(TradeIntent("AAPL", "BUY", 10), last_price=100.0, timestamp=FROZEN_TS)
        broker.submit_order(TradeIntent("AAPL", "SELL", 4), last_price=110.0, timestamp=LATER_TS)
        golden("paper_broker_partial_long_close", _broker_state(broker, {"AAPL": 110.0}))

    def test_full_long_close_zeroes_avg_price(self, golden):
        broker = PaperBroker(starting_cash=100_000.0, commission_per_order=1.0)
        broker.submit_order(TradeIntent("AAPL", "BUY", 10), last_price=100.0, timestamp=FROZEN_TS)
        broker.submit_order(TradeIntent("AAPL", "SELL", 10), last_price=90.0, timestamp=LATER_TS)
        golden("paper_broker_full_long_close_at_a_loss", _broker_state(broker, {"AAPL": 90.0}))

    def test_sell_through_a_long_flips_to_short(self, golden):
        """One SELL closes the long and opens a short with the remainder."""
        broker = PaperBroker(starting_cash=100_000.0, commission_per_order=1.0)
        broker.submit_order(TradeIntent("AAPL", "BUY", 10), last_price=100.0, timestamp=FROZEN_TS)
        broker.submit_order(TradeIntent("AAPL", "SELL", 25), last_price=110.0, timestamp=LATER_TS)
        golden("paper_broker_sell_flips_long_to_short", _broker_state(broker, {"AAPL": 110.0}))

    def test_averaging_into_a_short(self, golden):
        broker = PaperBroker(starting_cash=100_000.0, commission_per_order=1.0)
        broker.submit_order(TradeIntent("AAPL", "SELL", 10), last_price=100.0, timestamp=FROZEN_TS)
        broker.submit_order(TradeIntent("AAPL", "SELL", 10), last_price=120.0, timestamp=LATER_TS)
        golden("paper_broker_average_into_short", _broker_state(broker, {"AAPL": 110.0}))

    def test_partial_short_cover(self, golden):
        broker = PaperBroker(starting_cash=100_000.0, commission_per_order=1.0)
        broker.submit_order(TradeIntent("AAPL", "SELL", 10), last_price=100.0, timestamp=FROZEN_TS)
        broker.submit_order(TradeIntent("AAPL", "BUY", 4), last_price=90.0, timestamp=LATER_TS)
        golden("paper_broker_partial_short_cover", _broker_state(broker, {"AAPL": 90.0}))

    def test_full_short_cover_releases_reserve(self, golden):
        broker = PaperBroker(starting_cash=100_000.0, commission_per_order=1.0)
        broker.submit_order(TradeIntent("AAPL", "SELL", 10), last_price=100.0, timestamp=FROZEN_TS)
        broker.submit_order(TradeIntent("AAPL", "BUY", 10), last_price=90.0, timestamp=LATER_TS)
        golden("paper_broker_full_short_cover", _broker_state(broker, {"AAPL": 90.0}))

    def test_buy_through_a_short_flips_to_long(self, golden):
        broker = PaperBroker(starting_cash=100_000.0, commission_per_order=1.0)
        broker.submit_order(TradeIntent("AAPL", "SELL", 10), last_price=100.0, timestamp=FROZEN_TS)
        broker.submit_order(TradeIntent("AAPL", "BUY", 30), last_price=90.0, timestamp=LATER_TS)
        golden("paper_broker_buy_flips_short_to_long", _broker_state(broker, {"AAPL": 90.0}))

    def test_short_entry_commission_is_not_reserved(self, golden):
        """SUSPECTED DEFECT, pinned: short entry deducts commission from cash
        but adds only ``quantity * price`` to ``short_margin_reserved``
        (PaperBroker.py:335 vs 349). Cash falls by reserve+commission while the
        position only remembers the reserve, so equity drops by the commission
        twice over a round trip. Captured as-is.
        """
        broker = PaperBroker(starting_cash=100_000.0, commission_per_order=25.0)
        broker.submit_order(TradeIntent("AAPL", "SELL", 10), last_price=100.0, timestamp=FROZEN_TS)
        golden("paper_broker_short_entry_commission_accounting", _broker_state(broker, {"AAPL": 100.0}))

    def test_multi_symbol_portfolio(self, golden):
        broker = PaperBroker(starting_cash=100_000.0, commission_per_order=1.0, slippage_bps=5.0)
        broker.submit_order(TradeIntent("AAPL", "BUY", 10), last_price=100.0, timestamp=FROZEN_TS)
        broker.submit_order(TradeIntent("MSFT", "SELL", 5), last_price=200.0, timestamp=FROZEN_TS)
        broker.submit_order(TradeIntent("TSLA", "BUY", 2, order_type="LIMIT", limit_price=300.0),
                            last_price=400.0, timestamp=LATER_TS)
        golden("paper_broker_multi_symbol_portfolio",
               _broker_state(broker, {"AAPL": 105.0, "MSFT": 190.0, "TSLA": 400.0}))


class TestPaperBrokerReporting:
    def test_mark_to_market_falls_back_to_avg_price(self, golden):
        """A symbol missing from ``prices`` is valued at its own average cost."""
        broker = PaperBroker(starting_cash=100_000.0)
        broker.submit_order(TradeIntent("AAPL", "BUY", 10), last_price=100.0, timestamp=FROZEN_TS)
        broker.submit_order(TradeIntent("MSFT", "SELL", 5), last_price=200.0, timestamp=FROZEN_TS)
        golden("paper_broker_mark_to_market_fallbacks", {
            "no_prices": round(broker.mark_to_market_value({}), 6),
            "partial_prices": round(broker.mark_to_market_value({"AAPL": 150.0}), 6),
            "all_prices": round(broker.mark_to_market_value({"AAPL": 150.0, "MSFT": 180.0}), 6),
            "unknown_symbol_ignored": round(broker.mark_to_market_value({"NVDA": 1.0}), 6),
            "lowercase_key_ignored": round(broker.mark_to_market_value({"aapl": 150.0}), 6),
        })

    def test_mark_to_market_ignores_flat_positions(self, golden):
        """A closed position stays in ``positions`` with quantity 0 and no value."""
        broker = PaperBroker(starting_cash=100_000.0)
        broker.submit_order(TradeIntent("AAPL", "BUY", 10), last_price=100.0, timestamp=FROZEN_TS)
        broker.submit_order(TradeIntent("AAPL", "SELL", 10), last_price=110.0, timestamp=LATER_TS)
        golden("paper_broker_flat_position_retained", {
            "position_keys": sorted(broker.positions),
            "equity": round(broker.mark_to_market_value({"AAPL": 999.0}), 6),
            **_broker_state(broker, {"AAPL": 999.0}),
        })

    def test_empty_dataframes_have_no_columns(self, golden):
        """Degenerate shape: with no rows, pandas gives an entirely column-less frame."""
        broker = PaperBroker()
        golden("paper_broker_empty_dataframes", {
            "positions_df": _df_shape(broker.positions_df()),
            "orders_df": _df_shape(broker.orders_df()),
            "fills_df": _df_shape(broker.fills_df()),
        })

    def test_populated_dataframes(self, golden):
        broker = PaperBroker(starting_cash=100_000.0, commission_per_order=1.0)
        broker.submit_order(TradeIntent("AAPL", "BUY", 10, reason="entry", source="strategy"),
                            last_price=100.0, timestamp=FROZEN_TS)
        broker.submit_order(TradeIntent("AAPL", "SELL", 4, order_type="LIMIT", limit_price=105.0),
                            last_price=110.0, timestamp=LATER_TS)
        broker.submit_order(TradeIntent("MSFT", "BUY", 1, order_type="LIMIT", limit_price=50.0),
                            last_price=200.0, timestamp=LATER_TS)
        golden("paper_broker_populated_dataframes", {
            "positions_df": _df_shape(broker.positions_df()),
            "orders_df": _df_shape(broker.orders_df()),
            "fills_df": _df_shape(broker.fills_df()),
        })

    def test_summary_default_argument(self, golden):
        """``summary()`` with no prices marks everything at average cost."""
        broker = PaperBroker(starting_cash=100_000.0, commission_per_order=2.0)
        broker.submit_order(TradeIntent("AAPL", "BUY", 10), last_price=100.0, timestamp=FROZEN_TS)
        broker.submit_order(TradeIntent("MSFT", "SELL", 5), last_price=200.0, timestamp=FROZEN_TS)
        golden("paper_broker_summary_shapes", {
            "no_argument": _round(broker.summary()),
            "explicit_none": _round(broker.summary(None)),
            "empty_dict": _round(broker.summary({})),
            "with_prices": _round(broker.summary({"AAPL": 90.0, "MSFT": 210.0})),
        })


class TestRiskGuardToPaperBrokerHandoff:
    def test_approved_intent_flows_into_the_broker(self, golden):
        """The documented pipeline: RiskGuard.validate -> PaperBroker.submit_order.

        Note the broker is fed ``decision.intent`` (the cleaned copy), which is
        what normalizes symbol/side casing before it reaches the position book.
        """
        guard = RiskGuard(allowed_symbols={"AAPL"}, max_quantity=100, max_notional=50_000.0)
        decision = guard.validate(
            TradeIntent(symbol="  aapl ", side="buy", quantity="10", reason="signal", source="strategy"),
            last_price=100.0,
        )
        assert decision.approved, decision.message
        order = PaperBroker(starting_cash=100_000.0, slippage_bps=5.0)
        placed = order.submit_order(decision.intent, last_price=100.0, timestamp=FROZEN_TS)
        golden("risk_guard_to_paper_broker_handoff", {
            "decision": _decision_dict(decision),
            "order": _order_dict(placed),
            **_broker_state(order, {"AAPL": 100.0}),
        })

    def test_rejected_intent_never_reaches_the_broker(self):
        """A rejection carries ``intent=None``, so there is nothing to submit."""
        guard = RiskGuard(max_notional=100.0)
        decision = guard.validate(TradeIntent("AAPL", "BUY", 10), last_price=100.0)
        assert decision.approved is False
        assert decision.intent is None
