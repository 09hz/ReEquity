"""Final-holdout reservation, regime labelling and holdout evaluation.

Ported from the hand-run Auto Lab walk-forward self-test (bd ReEquity-37j.7).
"""

from __future__ import annotations

import pandas as pd
import pytest

from services.ai.auto_lab_orchestrator.models import NormalizedBacktestResult, StrategyCandidate
from services.ai.auto_lab_orchestrator.walk_forward_runner import (
    best_holdout_symbol_fields,
    build_argument_parser,
    classify_holdout_regime,
    reserve_final_holdout,
    run_final_holdout_test,
)

HOLDOUT_KWARGS = {
    "symbol": "AMD",
    "timeframe": "1d",
    "initial_cash": 10000.0,
    "target_equity": 10800.0,
    "max_drawdown_pct": 30.0,
    "commission_per_order": 1.25,
    "slippage_bps": 6.0,
}


@pytest.fixture
def sample_bars() -> pd.DataFrame:
    return pd.DataFrame(
        {
            "date": pd.date_range("2024-01-01", periods=90, freq="D"),
            "open": range(90),
            "high": range(1, 91),
            "low": range(90),
            "close": range(1, 91),
            "volume": [1000] * 90,
        }
    )


@pytest.fixture
def candidate() -> StrategyCandidate:
    return StrategyCandidate(
        candidate_id="fixed_candidate", name="Fixed Candidate", family="contract"
    )


class FakeHoldoutAdapter:
    def __init__(self):
        self.calls = []

    def run_candidate(self, candidate, bars, goal, symbol):
        self.calls.append(
            {
                "candidate_id": candidate.candidate_id,
                "rows": len(bars),
                "commission": goal.commission_per_order,
                "slippage_bps": goal.slippage_bps,
            }
        )
        return NormalizedBacktestResult(
            candidate_id=candidate.candidate_id,
            symbol=symbol,
            status="ok",
            engine="contract",
            metrics={
                "total_return_pct": 8.0,
                "final_equity": 10800.0,
                "max_drawdown_pct": 4.0,
                "trade_count": 3,
                "win_rate_pct": 66.67,
                "profit_factor": 1.5,
                "fees": 4.0,
                "slippage": 2.0,
            },
        )


class ErrorHoldoutAdapter:
    def run_candidate(self, candidate, bars, goal, symbol):
        return NormalizedBacktestResult(
            candidate_id=candidate.candidate_id,
            symbol=symbol,
            status="error",
            engine="contract",
            errors=["Strategy parser rejected the candidate."],
            warnings=["Diagnostic warning."],
        )


def test_holdout_is_reserved_from_the_end_of_the_bars(sample_bars):
    split = reserve_final_holdout(sample_bars, holdout_pct=20, min_holdout_bars=20)

    assert split["holdout_available"] is True
    assert len(split["validation_bars"]) == 70
    assert len(split["holdout_bars"]) == 20
    assert split["holdout_rows"] == 20
    assert split["validation_end"] < split["holdout_start"]


def test_holdout_respects_the_minimum_bar_count(sample_bars):
    split = reserve_final_holdout(sample_bars, holdout_pct=5, min_holdout_bars=20)

    assert len(split["validation_bars"]) == 70
    assert split["holdout_rows"] == 20


def test_holdout_is_unavailable_when_bars_are_too_few(sample_bars):
    split = reserve_final_holdout(sample_bars.iloc[:20], holdout_pct=20, min_holdout_bars=20)

    assert split["holdout_available"] is False
    assert len(split["validation_bars"]) == 20
    assert len(split["holdout_bars"]) == 0


def test_holdout_regime_classification(sample_bars):
    low_vol_uptrend = sample_bars.iloc[:30].copy()
    low_vol_uptrend["close"] = [100.0 + (index * 0.5) for index in range(30)]
    assert classify_holdout_regime(low_vol_uptrend) == "uptrend_low_volatility"

    high_vol_sideways = sample_bars.iloc[:6].copy()
    high_vol_sideways["close"] = [100.0, 110.0, 90.0, 110.0, 90.0, 100.0]
    assert classify_holdout_regime(high_vol_sideways) == "sideways_high_volatility"


def test_holdout_evaluation_runs_once_on_holdout_bars_with_rolling_costs(sample_bars, candidate):
    split = reserve_final_holdout(sample_bars, holdout_pct=20, min_holdout_bars=20)
    adapter = FakeHoldoutAdapter()

    result = run_final_holdout_test(
        adapter=adapter,
        candidate=candidate,
        holdout_bars=split["holdout_bars"],
        holdout_available=split["holdout_available"],
        **HOLDOUT_KWARGS,
    )

    assert adapter.calls == [
        {"candidate_id": "fixed_candidate", "rows": 20, "commission": 1.25, "slippage_bps": 6.0}
    ]
    assert result["holdout_available"] is True
    assert result["holdout_rows"] == 20
    assert result["holdout_score"] > 0
    assert result["holdout_engine_pass"] is True
    assert result["holdout_objective_hit"] is True
    assert result["holdout_fees"] == 4.0
    assert result["holdout_slippage"] == 2.0
    assert result["holdout_regime"] == "uptrend_low_volatility"
    assert result["holdout_errors"] == []
    assert result["holdout_warnings"] == []

    best = best_holdout_symbol_fields(result)
    assert best["best_holdout_available"] is True
    assert best["best_holdout_score"] == result["holdout_score"]
    assert best["best_holdout_regime"] == "uptrend_low_volatility"


def test_holdout_engine_errors_fail_the_holdout_and_surface_diagnostics(sample_bars, candidate):
    split = reserve_final_holdout(sample_bars, holdout_pct=20, min_holdout_bars=20)

    result = run_final_holdout_test(
        adapter=ErrorHoldoutAdapter(),
        candidate=candidate,
        holdout_bars=split["holdout_bars"],
        holdout_available=True,
        **HOLDOUT_KWARGS,
    )

    assert result["holdout_engine_pass"] is False
    assert result["holdout_errors"] == ["Strategy parser rejected the candidate."]
    assert result["holdout_warnings"] == ["Diagnostic warning."]


def test_unavailable_holdout_never_calls_the_adapter(sample_bars, candidate):
    split = reserve_final_holdout(sample_bars.iloc[:20], holdout_pct=20, min_holdout_bars=20)
    adapter = FakeHoldoutAdapter()

    result = run_final_holdout_test(
        adapter=adapter,
        candidate=candidate,
        holdout_bars=split["holdout_bars"],
        holdout_available=False,
        **HOLDOUT_KWARGS,
    )

    assert adapter.calls == []
    assert result["holdout_available"] is False
    assert result["holdout_regime"] == "unavailable"


def test_holdout_flagged_unavailable_is_not_run_even_when_bars_exist(sample_bars, candidate):
    # The split's availability flag, not the mere presence of rows, decides.
    adapter = FakeHoldoutAdapter()

    result = run_final_holdout_test(
        adapter=adapter,
        candidate=candidate,
        holdout_bars=sample_bars.iloc[-20:].reset_index(drop=True),
        holdout_available=False,
        **HOLDOUT_KWARGS,
    )

    assert adapter.calls == []
    assert result["holdout_available"] is False


def test_best_holdout_fields_default_when_no_holdout_ran():
    empty = best_holdout_symbol_fields({})
    assert empty["best_holdout_available"] is False
    assert empty["best_holdout_rows"] == 0


def test_cli_holdout_and_worker_defaults():
    defaults = build_argument_parser().parse_args([])
    assert defaults.holdout_pct == 20.0
    assert defaults.holdout_min_bars == 20
    assert defaults.workers == 2
    assert defaults.no_cache is False
    assert defaults.candidate_packet == ""
    assert defaults.no_universe_packet is False


def test_cli_holdout_and_worker_overrides():
    override = build_argument_parser().parse_args(
        ["--holdout-pct", "25", "--holdout-min-bars", "30", "--workers", "1", "--no-cache"]
    )
    assert override.holdout_pct == 25.0
    assert override.holdout_min_bars == 30
    assert override.workers == 1
    assert override.no_cache is True
