"""The core engines model execution costs and named orders the way Auto Lab expects.

Ported from the hand-run ``core_engine_smoke_test.py`` (bd ReEquity-37j.7). Its
deterministic execution-model checks are ported verbatim. Its final step ran
the discovered seeds through ``CoreStrategyBacktestAdapter`` and only PRINTED
the pass counts (it failed only under ``--strict`` with zero engine passes).
That is ported as: at least one seed produces a usable core-engine result, with
the orchestrator writing under ``tmp_path`` instead of the real ``Live/data``.
"""

from __future__ import annotations

from types import SimpleNamespace

import pandas as pd
import pytest

from core.BackTestEngine import BackTestEngine
from core.StrategyEngine import StrategyEngine
from services.ai.auto_lab_orchestrator.adapters import (
    CoreStrategyBacktestAdapter,
    normalize_core_backtest_result,
)
from services.ai.auto_lab_orchestrator.models import ExperimentGoal
from services.ai.auto_lab_orchestrator.orchestrator import AutoLabOrchestrator
from services.ai.auto_lab_orchestrator.sample_data import make_sample_bars_dataframe
from services.ai.auto_lab_orchestrator.seed_library import discover_strategy_seed_candidates
from services.ai.strategy_grammar_guard import validate_strategy_lab_script

ENTRY_CLOSE_SCRIPT = "\n".join(
    [
        "longSignal = close > 100",
        "exitSignal = close < 100",
        "entry Long long when longSignal",
        "close Long when exitSignal",
    ]
)
LEGACY_ORDER_SCRIPT = "\n".join(
    [
        "longSignal = close > 100",
        "exitSignal = close < 100",
        "buy when longSignal",
        "sell when exitSignal",
    ]
)


@pytest.fixture
def execution_bars():
    return pd.DataFrame(
        {
            "time": pd.date_range("2026-01-01", periods=4, freq="D"),
            "open": [100.0, 120.0, 130.0, 150.0],
            "high": [112.0, 127.0, 142.0, 152.0],
            "low": [98.0, 118.0, 128.0, 148.0],
            "close": [110.0, 125.0, 140.0, 150.0],
        }
    )


@pytest.fixture
def execution_signals(execution_bars):
    times = execution_bars["time"]
    return [
        SimpleNamespace(index=0, time=times[0], side="BUY", price=110.0, rule="entry"),
        SimpleNamespace(index=2, time=times[2], side="SELL", price=140.0, rule="exit"),
        SimpleNamespace(index=3, time=times[3], side="BUY", price=150.0, rule="final_bar_entry"),
    ]


@pytest.fixture
def order_bars():
    return pd.DataFrame(
        {
            "time": pd.date_range("2026-02-01", periods=6, freq="D"),
            "open": [99.0, 101.0, 102.0, 98.0, 101.0, 97.0],
            "high": [100.0, 103.0, 104.0, 100.0, 103.0, 99.0],
            "low": [97.0, 99.0, 100.0, 96.0, 99.0, 95.0],
            "close": [99.0, 101.0, 102.0, 98.0, 101.0, 97.0],
            "volume": [1000, 1100, 1200, 1300, 1400, 1500],
        }
    )


def test_next_open_fills_charge_commission_and_slippage(execution_bars, execution_signals):
    result = BackTestEngine().run(
        bars=execution_bars,
        signals=execution_signals,
        initial_cash=1000.0,
        quantity=1,
        execution_mode="next_open",
        commission_per_order=1.0,
        slippage_bps=100.0,
    )

    assert result.execution_mode == "next_open"
    assert result.trade_count == 1
    assert round(result.trades[0].entry_price, 4) == 121.2
    assert round(result.trades[0].exit_price, 4) == 148.5
    assert round(result.trades[0].pnl, 4) == 25.3
    assert round(result.final_equity, 4) == 1025.3
    assert round(result.total_commission, 4) == 2.0
    assert round(result.total_slippage, 4) == 2.7
    # The BUY on the final bar has no next open to fill at.
    assert result.unfilled_signal_count == 1

    normalized = normalize_core_backtest_result(
        result, candidate_id="execution_contract", symbol="TEST", engine="core"
    )
    assert normalized.metrics["execution_mode"] == "next_open"
    assert normalized.metrics["fees"] == 2.0
    assert round(normalized.metrics["slippage"], 4) == 2.7


def test_same_close_fills_at_the_signal_bar_close(execution_bars, execution_signals):
    result = BackTestEngine().run(
        bars=execution_bars,
        signals=execution_signals,
        initial_cash=1000.0,
        quantity=1,
        execution_mode="same_close",
    )
    assert result.execution_mode == "same_close"
    assert round(result.trades[0].entry_price, 4) == 110.0
    assert round(result.trades[0].exit_price, 4) == 140.0
    assert round(result.final_equity, 4) == 1030.0


def test_experiment_goals_default_to_next_open_with_a_basis_point_of_slippage():
    goal = ExperimentGoal()
    assert goal.execution_mode == "next_open"
    assert goal.commission_per_order == 0.0
    assert goal.slippage_bps == 1.0


def test_named_entry_close_orders_match_legacy_buy_sell(order_bars):
    engine = StrategyEngine()
    named = engine.run(ENTRY_CLOSE_SCRIPT, order_bars)
    legacy = engine.run(LEGACY_ORDER_SCRIPT, order_bars)

    assert named.errors == []
    assert legacy.errors == []
    assert [signal.side for signal in named.signals] == ["BUY", "SELL", "BUY", "SELL"]

    def shape(result):
        return [
            (i.action, i.position_id, i.direction, i.side, i.index) for i in result.order_intents
        ]

    assert shape(named) == shape(legacy)
    for intent in named.order_intents + legacy.order_intents:
        assert intent.auto_execute is False
        assert intent.order_type == "MARKET"
        assert intent.source == "strategy_engine"


def test_order_intents_are_filtered_to_a_bar_window(order_bars):
    engine = StrategyEngine()
    named = engine.run(ENTRY_CLOSE_SCRIPT, order_bars)
    window = order_bars.iloc[:4].reset_index(drop=True)
    filtered = engine.filter_result_to_bars(named, order_bars, window)
    assert [intent.index for intent in filtered.order_intents] == [1, 3]


def test_named_order_signals_backtest_as_round_trips(order_bars):
    named = StrategyEngine().run(ENTRY_CLOSE_SCRIPT, order_bars)
    result = BackTestEngine().run(
        bars=order_bars,
        signals=named.signals,
        initial_cash=1000.0,
        quantity=1,
        execution_mode="same_close",
    )
    assert result.trade_count == 2


def test_short_entries_are_rejected_as_long_only(order_bars):
    result = StrategyEngine().run("entry Short short when close > 100", order_bars)
    assert any("long" in error.lower() for error in result.errors)


def test_the_grammar_guard_accepts_named_orders_and_rejects_unsupported_ones():
    assert validate_strategy_lab_script(ENTRY_CLOSE_SCRIPT) == []

    def codes(script):
        return {issue.code for issue in validate_strategy_lab_script(script)}

    assert "unsupported-strategy-entry" in codes("entry Short short when close > 100")
    assert "unsupported-pine-order" in codes('strategy.entry("Long", strategy.long)')
    assert "unsupported-strategy-close" in codes("close Long")


def test_at_least_one_seed_produces_a_usable_core_engine_result(tmp_path, live_root):
    symbol = "AMD"
    candidates = discover_strategy_seed_candidates(
        live_root=live_root, symbol=symbol, max_examples=8, include_built_ins=True
    )
    goal = ExperimentGoal(
        question="Run strategy seeds through the core engines on synthetic bars.",
        symbols=[symbol],
        timeframe="1d",
        starting_cash=12000.0,
        target_equity=24000.0,
        max_drawdown_pct=30.0,
        min_trades=1,
        max_runs=len(candidates),
        simulation_only=True,
    )
    orchestrator = AutoLabOrchestrator(adapter=CoreStrategyBacktestAdapter(), live_root=tmp_path)

    run = orchestrator.run_experiment(
        goal=goal,
        candidates=candidates,
        bars_by_symbol={symbol: make_sample_bars_dataframe(symbol=symbol, days=220)},
    )

    assert any(scorecard.engine_pass for scorecard in run.scorecards)
