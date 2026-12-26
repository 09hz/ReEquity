"""Walk-forward promotion decisions, the paper review queue and its visual overlay.

Ported from the hand-run Auto Lab walk-forward self-test (bd ReEquity-37j.7).
``StrategyOverlayService`` keeps its cache in memory and persists nothing, so
it is exercised directly.
"""

from __future__ import annotations

import plotly.graph_objects as go
import pytest

from renderers.strategy_overlay_renderer import StrategyOverlayRenderer
from services.ai.auto_lab_orchestrator.sample_data import make_sample_bars_dataframe
from services.ai.auto_lab_orchestrator.walk_forward_reporter import (
    build_paper_review_overlay,
    build_paper_review_queue,
    build_walk_forward_payload,
    decide_promotion,
    render_top_walk_forward_strategy_algorithm,
)
from services.strategy_overlay_service import StrategyOverlayService

SETTINGS = {"max_drawdown_pct": 30.0}

PROMOTABLE = {
    "symbol": "AMD",
    "candidate_id": "promotion_contract",
    "script": "\n".join(
        [
            "fast = ema(close, 9)",
            "slow = ema(close, 21)",
            "plot fast",
            "plot slow",
            "buy when crossover(fast, slow)",
            "sell when crossunder(fast, slow)",
        ]
    ),
    "test_engine_pass": True,
    "test_research_pass": True,
    "rolling_status": "robust",
    "rolling_pass_rate_pct": 100.0,
    "holdout_available": True,
    "holdout_engine_pass": True,
    "holdout_research_pass": True,
    "holdout_max_drawdown_pct": 8.0,
}

MANUAL_STORE = {
    "script": "r = rsi(close, 14)",
    "enabled": True,
    "nonce": 4,
    "source": "strategy_lab_manual",
}


def _payload(candidate, run_id="promotion_contract"):
    return build_walk_forward_payload(
        walk_forward_run_id=run_id,
        symbols=["AMD"],
        settings=SETTINGS,
        symbol_results=[{"symbol": "AMD", "validated_candidates": [candidate]}],
    )


@pytest.fixture
def review_candidate() -> dict:
    return build_paper_review_queue(_payload(dict(PROMOTABLE)))["candidates"][0]


def test_candidate_passing_every_stage_is_promoted():
    decision, _reasons = decide_promotion(dict(PROMOTABLE), SETTINGS)
    assert decision == "promote"


def test_missing_test_engine_result_sends_candidate_to_review():
    candidate = dict(PROMOTABLE)
    candidate.pop("test_engine_pass")

    decision, reasons = decide_promotion(candidate, SETTINGS)

    assert decision == "review"
    assert any("Test 2 engine" in reason for reason in reasons)


def test_failed_holdout_research_rejects_candidate():
    decision, _reasons = decide_promotion(dict(PROMOTABLE, holdout_research_pass=False), SETTINGS)
    assert decision == "reject"


def test_payload_ranks_with_decision_without_mutating_source_rows():
    source_results = [{"symbol": "AMD", "validated_candidates": [dict(PROMOTABLE)]}]

    payload = build_walk_forward_payload(
        walk_forward_run_id="promotion_contract",
        symbols=["AMD"],
        settings=SETTINGS,
        symbol_results=source_results,
    )

    assert "promotion_decision" not in source_results[0]["validated_candidates"][0]
    assert payload["ranked_validated_candidates"][0]["promotion_decision"] == "promote"


def test_paper_review_queue_holds_promoted_candidates_pending_approval():
    queue = build_paper_review_queue(_payload(dict(PROMOTABLE)))

    # Persisted data schema identifier, not a code name.
    assert queue["schema_version"] == "paper_review_queue_v24_0"
    assert queue["auto_execute"] is False
    assert queue["candidate_count"] == 1
    candidate = queue["candidates"][0]
    assert candidate["candidate_id"] == "promotion_contract"
    assert candidate["review_status"] == "pending_user_approval"
    assert candidate["auto_execute"] is False
    assert candidate["risk_policy"] == {
        "max_position_pct": 20.0,
        "max_daily_loss_pct": 2.0,
        "max_drawdown_pct": 10.0,
        "max_orders_per_day": 10,
        "allow_short": False,
    }


def test_rejected_candidates_never_enter_the_paper_review_queue():
    rejected = _payload(dict(PROMOTABLE, holdout_research_pass=False), run_id="rejected_contract")
    assert build_paper_review_queue(rejected)["candidate_count"] == 0


def test_review_overlay_is_visual_only(review_candidate):
    overlay = build_paper_review_overlay(review_candidate)

    assert overlay["source"] == "auto_lab_paper_review"
    assert overlay["symbol"] == "AMD"
    assert overlay["candidate_id"] == "promotion_contract"
    assert overlay["script"] == PROMOTABLE["script"]
    assert overlay["enabled"] is True
    assert overlay["visual_only"] is True
    assert overlay["auto_execute"] is False


@pytest.mark.parametrize(
    "change",
    [{"promotion_decision": "review"}, {"script": ""}],
    ids=["not_promoted", "empty_script"],
)
def test_invalid_candidates_do_not_create_review_overlays(review_candidate, change):
    with pytest.raises(ValueError):
        build_paper_review_overlay({**review_candidate, **change})


def test_strategy_store_follows_the_review_lifecycle(review_candidate):
    overlay = build_paper_review_overlay(review_candidate)
    service = StrategyOverlayService()

    synced = service.sync_review_store(
        {"review_status": "active_paper_review", "overlay": overlay}, dict(MANUAL_STORE)
    )
    assert synced["source"] == "auto_lab_paper_review"
    assert synced["nonce"] == 5
    assert service.script_for_symbol(synced, "AMD") == PROMOTABLE["script"]
    assert service.script_for_symbol(synced, "NVDA") == ""

    cleared = service.sync_review_store({"review_status": "inactive"}, synced)
    assert cleared == {
        "script": "",
        "enabled": False,
        "nonce": 6,
        "source": "auto_lab_paper_review",
    }

    assert service.sync_review_store({"review_status": "inactive"}, dict(MANUAL_STORE)) is None
    assert service.script_for_symbol(MANUAL_STORE, "NVDA") == MANUAL_STORE["script"]


def test_review_overlay_script_runs_and_renders_its_plots(review_candidate):
    service = StrategyOverlayService()
    synced = service.sync_review_store(
        {
            "review_status": "active_paper_review",
            "overlay": build_paper_review_overlay(review_candidate),
        },
        dict(MANUAL_STORE),
    )
    bars = make_sample_bars_dataframe(symbol="AMD", days=180).rename(columns={"date": "time"})

    snapshot = service.get_or_run(
        script=service.script_for_symbol(synced, "AMD"),
        bars=bars,
        symbol="AMD",
        timeframe="1d",
        source_label="replay",
    )

    assert snapshot is not None
    assert snapshot.errors == []
    assert {"fast", "slow"}.issubset(snapshot.result.lines)
    assert {"fast", "slow"}.issubset(set(snapshot.result.plots))

    figure = StrategyOverlayRenderer().add_to_figure(
        fig=go.Figure(),
        engine=service.engine,
        chart_bars=bars,
        strategy_result=snapshot.result,
        is_replay_playing=False,
        context="walk_forward_overlay_test",
    )
    assert {"fast", "slow"}.issubset({str(trace.name) for trace in figure.data})


def test_report_describes_partial_rolling_survival():
    report = render_top_walk_forward_strategy_algorithm(
        {
            "ranked_validated_candidates": [
                {
                    "symbol": "AMD",
                    "candidate_id": "contract_candidate",
                    "rolling_status": "partial",
                    "rolling_pass_rate_pct": 33.33,
                    "rolling_worst_score": 42,
                    "rolling_worst_drawdown_pct": 18,
                    "rolling_commission_per_order": 1,
                    "rolling_slippage_bps": 5,
                }
            ]
        }
    )
    assert "Test 3 survived some rolling stress windows" in report
    assert "run rolling walk-forward windows" not in report
