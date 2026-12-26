"""An active Auto Lab paper review enforces its risk policy on paper orders.

Ported from the hand-run Auto Lab walk-forward self-test (bd ReEquity-37j.7).
Everything runs against an in-memory ``PaperBroker``.
"""

from __future__ import annotations

from datetime import datetime

import pytest

from core.PaperBroker import PaperBroker
from core.RiskGuard import TradeIntent
from services.ai.auto_lab_orchestrator.walk_forward_reporter import (
    build_paper_review_queue,
    build_walk_forward_payload,
)
from services.paper_trading_service import PaperTradingService

STRICT_POLICY = {
    "max_position_pct": 20,
    "max_daily_loss_pct": 2,
    "max_drawdown_pct": 10,
    "max_orders_per_day": 10,
    "allow_short": False,
}


@pytest.fixture
def review_candidate() -> dict:
    promotable = {
        "symbol": "AMD",
        "candidate_id": "promotion_contract",
        "script": "fast = ema(close, 9)\nslow = ema(close, 21)\nbuy when crossover(fast, slow)",
        "test_engine_pass": True,
        "test_research_pass": True,
        "rolling_status": "robust",
        "rolling_pass_rate_pct": 100.0,
        "holdout_available": True,
        "holdout_engine_pass": True,
        "holdout_research_pass": True,
        "holdout_max_drawdown_pct": 8.0,
    }
    payload = build_walk_forward_payload(
        walk_forward_run_id="promotion_contract",
        symbols=["AMD"],
        settings={"max_drawdown_pct": 30.0},
        symbol_results=[{"symbol": "AMD", "validated_candidates": [promotable]}],
    )
    return build_paper_review_queue(payload)["candidates"][0]


def _service(cash: float = 10000.0) -> PaperTradingService:
    return PaperTradingService(broker=PaperBroker(starting_cash=cash))


def test_non_promoted_candidate_cannot_activate_review(review_candidate):
    with pytest.raises(ValueError):
        _service().activate_review({**review_candidate, "promotion_decision": "review"})


def test_activation_places_no_orders(review_candidate):
    service = _service()
    orders_before = len(service.broker.orders)

    active = service.activate_review(review_candidate, risk_policy=STRICT_POLICY)

    assert active["review_status"] == "active_paper_review"
    assert active["candidate_id"] == "promotion_contract"
    assert active["auto_execute"] is False
    assert len(service.broker.orders) == orders_before


def test_review_blocks_other_symbols_automation_oversize_and_daily_loss(review_candidate):
    service = _service()
    service.activate_review(review_candidate, risk_policy=STRICT_POLICY)

    decision, order = service.market_buy("NVDA", 1, 100)
    assert decision.approved is False and order is None
    assert "review symbol" in decision.message.lower()

    automatic = TradeIntent(symbol="AMD", side="BUY", quantity=1, source="strategy:auto_lab")
    decision, order = service.submit_intent(automatic, last_price=100)
    assert decision.approved is False and order is None
    assert "manual orders" in decision.message.lower()

    decision, order = service.market_buy("AMD", 21, 100)
    assert decision.approved is False and order is None
    assert "position" in decision.message.lower()

    decision, order = service.market_buy("AMD", 10, 100)
    assert decision.approved is True and order is not None
    decision, order = service.market_sell("AMD", 10, 50)
    assert decision.approved is True and order is not None
    decision, order = service.market_buy("AMD", 1, 50)
    assert decision.approved is False and order is None
    assert "daily loss" in decision.message.lower()


def test_daily_order_limit_applies_until_review_is_deactivated(review_candidate):
    service = _service()
    service.activate_review(
        review_candidate,
        risk_policy={
            "max_position_pct": 20,
            "max_daily_loss_pct": 100,
            "max_drawdown_pct": 100,
            "max_orders_per_day": 1,
            "allow_short": False,
        },
    )
    assert service.market_buy("AMD", 1, 100)[0].approved is True
    assert service.market_sell("AMD", 1, 100)[0].approved is True
    decision, order = service.market_buy("AMD", 1, 100)
    assert decision.approved is False and order is None
    assert "order limit" in decision.message.lower()

    inactive = service.deactivate_review()
    assert inactive["review_status"] == "inactive"
    assert service.market_buy("NVDA", 1, 100)[0].approved is True


def test_preexisting_positions_can_be_exited_but_not_added_to(review_candidate):
    service = _service()
    assert service.market_buy("NVDA", 1, 100)[0].approved is True
    service.activate_review(review_candidate)

    assert service.market_sell("NVDA", 1, 100)[0].approved is True
    decision, order = service.market_buy("NVDA", 1, 100)
    assert decision.approved is False and order is None
    assert "review symbol" in decision.message.lower()


def test_large_preexisting_position_exits_fully_despite_position_cap(review_candidate):
    broker = PaperBroker(starting_cash=100000.0)
    broker.submit_order(
        TradeIntent(symbol="NVDA", side="BUY", quantity=300, source="manual"), last_price=100
    )
    service = PaperTradingService(broker=broker)
    service.activate_review(review_candidate)

    decision, order = service.market_sell("NVDA", 300, 100)

    assert decision.approved is True and order is not None
    assert service.broker.get_position_quantity("NVDA") == 0


def test_daily_loss_uses_replay_timestamps(review_candidate):
    replay_time = datetime(2024, 7, 17, 10, 0)
    service = _service()
    service.activate_review(review_candidate, timestamp=replay_time)

    def submit(side, quantity, price):
        return service.submit_intent(
            TradeIntent(symbol="AMD", side=side, quantity=quantity, source="manual:replay"),
            last_price=price,
            timestamp=replay_time,
        )

    assert submit("BUY", 10, 100)[0].approved is True
    assert submit("SELL", 10, 50)[0].approved is True
    assert service.review_status({"AMD": 50})["daily_loss_pct"] >= 5.0
    decision, order = submit("BUY", 1, 50)
    assert decision.approved is False and order is None
    assert "daily loss" in decision.message.lower()
