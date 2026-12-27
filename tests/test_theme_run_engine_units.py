"""Theme run results are converted from the engine's percentages to fractions.

bd ReEquity-7ti.1, ported to Auto Lab's Theme run mode (bd ReEquity-3d0.7).
The Research Loop parsed ``BacktestResult`` itself; a Theme run takes Auto
Lab's normalized result (``adapters.normalize_core_backtest_result``) and
``theme_evaluation.symbol_result_from_engine`` turns it into fractions.

UNITS - the trap this file pins. ``total_return_pct`` and ``max_drawdown_pct``
are PERCENTAGES (``BackTestEngine.py`` multiplies by 100, and Auto Lab stores
the drawdown as a positive magnitude). The drawdown gate compares FRACTIONS
(a limit like -0.45). A passthrough reads a -20% drawdown as -20.0, so every
candidate would be rejected for ``relative_drawdown_limit_breach``.
"""

from __future__ import annotations

import pandas as pd
import pytest

from core.BackTestEngine import BackTestEngine, BacktestResult
from core.StrategyEngine import StrategyEngine
from services.ai.auto_lab_orchestrator.adapters import normalize_core_backtest_result
from services.ai.auto_lab_orchestrator.theme_evaluation import symbol_result_from_engine

SCRIPT = "fast = ta.ema(close, 9)\nslow = ta.ema(close, 21)\nbuy when ta.crossover(fast, slow)\nsell when ta.crossunder(fast, slow)\n"


@pytest.fixture
def real_result(bars: pd.DataFrame) -> BacktestResult:
    """A genuine BacktestResult from the real two-stage engine pipeline, not a hand-built one."""
    signals = StrategyEngine().run(SCRIPT, bars).signals
    assert signals, "fixture produced no signals; the conversion test would be vacuous"
    result = BackTestEngine().run(bars, signals, initial_cash=100_000.0, quantity=10)
    assert result.trade_count > 0, "fixture produced no trades; nothing to convert"
    return result


def _converted(result: BacktestResult):
    normalized = normalize_core_backtest_result(
        result=result, candidate_id="c", symbol="AMD", engine="core"
    )
    return symbol_result_from_engine(normalized, symbol="AMD")


def test_converts_the_projects_own_backtest_result(real_result):
    converted = _converted(real_result)
    assert converted.symbol == "AMD"
    assert converted.trade_count == real_result.trade_count


def test_percentage_fields_are_converted_to_fractions(real_result):
    """The assertion that would have caught a straight passthrough."""
    converted = _converted(real_result)

    assert converted.total_return == pytest.approx(real_result.total_return_pct / 100.0, abs=1e-6)
    assert converted.max_drawdown == pytest.approx(
        -abs(real_result.max_drawdown_pct) / 100.0, abs=1e-6
    )
    assert converted.win_rate == pytest.approx(real_result.win_rate_pct / 100.0, abs=1e-6)
    # A drawdown is a loss or nothing; as a fraction it cannot leave [-1, 0].
    assert -1.0 <= converted.max_drawdown <= 0.0


def test_sharpe_is_computed_because_the_engine_does_not_report_it(real_result):
    assert not hasattr(real_result, "sharpe"), (
        "BacktestResult now reports sharpe directly; prefer the engine's value "
        "and delete the computation rather than keeping two sources."
    )
    converted = _converted(real_result)

    assert isinstance(converted.sharpe, float)
    assert converted.sharpe != 0.0
    assert "sharpe:computed_from_equity_curve" in converted.warnings


def test_empty_result_yields_zero_sharpe_and_warn_quality():
    """A no-bars result must convert, with an honest zero rather than an error."""
    empty = BackTestEngine().run(pd.DataFrame(), [])

    converted = _converted(empty)

    assert converted.trade_count == 0
    assert converted.sharpe == 0.0
    assert converted.data_quality == "WARN", (
        "a result with no bars must not be reported as PASS quality"
    )
