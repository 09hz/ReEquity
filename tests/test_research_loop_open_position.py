"""A frame that ends holding a position must say so. bd ReEquity-1th.

The engine marks an open position at the last close: it IS in final_equity and
total_return_pct, but it is NOT a trade, so trade_count, win_rate_pct and the
profit factor exclude it. Without a warning that marked return is presented
identically to a realised one.

trend_pullback's only exit is a fast/slow MA crossunder, and the script language
cannot express its max_hold_days, so nothing bounds how long it holds.
"""
from __future__ import annotations

from types import SimpleNamespace

import numpy as np
import pandas as pd
import pytest

from core.BackTestEngine import BackTestEngine
from core.StrategyEngine import StrategyEngine
from services.research_loop import backtest_engine_adapter as adapter_module
from services.research_loop.backtest_engine_adapter import (
    SafeBackTestEngineAdapter,
    parse_core_backtest_result,
)
from services.research_loop.bars_adapter import BarsPayload
from services.research_loop.models import ResearchLoopConfig, StrategyCandidate
from services.research_loop.strategy_candidate_generator import FAMILIES
from services.research_loop.strategy_script_builder import build_strategy_script

OPEN_SEED = 99
CLOSED_SEED = 3
BAR_COUNT = 300


def _random_walk(seed: int) -> pd.DataFrame:
    rng = np.random.default_rng(seed)
    close = 100.0 * np.exp(np.cumsum(rng.normal(0.0004, 0.012, BAR_COUNT)))
    open_ = np.r_[close[0], close[:-1]]
    return pd.DataFrame(
        {
            "time": pd.date_range("2024-01-01", periods=BAR_COUNT, freq="B"),
            "open": open_,
            "high": np.maximum(open_, close) * 1.004,
            "low": np.minimum(open_, close) * 0.996,
            "close": close,
            "volume": 1_000_000,
        }
    )


def _candidate() -> StrategyCandidate:
    """trend_pullback with its shipped base parameters, not a seeded variant."""
    (family,) = [f for f in FAMILIES if f["family"] == "trend_pullback"]
    return StrategyCandidate(
        candidate_id="open_position",
        strategy_name="Trend Pullback",
        strategy_family="trend_pullback",
        hypothesis=family["hypothesis"],
        symbols=["AMD"],
        timeframe="1d",
        parameters=dict(family["base"]),
    )


def _engine_run(bars: pd.DataFrame):
    script = build_strategy_script(_candidate(), bar_count=len(bars)).script
    signals = StrategyEngine().run(script, bars).signals
    config = ResearchLoopConfig()
    result = BackTestEngine().run(
        bars,
        signals,
        initial_cash=config.initial_cash,
        sizing_mode=config.sizing_mode,
        cash_exposure_pct=config.cash_exposure_pct,
    )
    return signals, result


def _bars_since_last_flat(result) -> int:
    """Expected holding period, computed independently of the adapter."""
    held = result.equity_curve["position_qty"] > 0
    entry_bar = held[~held].index[-1] + 1
    return len(held) - 1 - entry_bar


def _evaluate(monkeypatch, repo_root, bars: pd.DataFrame):
    """Drive the real adapter path; only the bar source is substituted."""

    def _fake(repo_root, symbol, timeframe="1d", max_rows=5000, allow_synthetic=False):
        return BarsPayload(
            symbol=symbol,
            timeframe="1d",
            source_path="seeded_random_walk",
            row_count=len(bars),
            columns=list(bars.columns),
            engine_input=bars,
            note="seeded",
        )

    monkeypatch.setattr(adapter_module, "build_engine_bars", _fake)
    config = ResearchLoopConfig(symbols=["AMD"], repo_root=str(repo_root), min_trades=1)
    evaluation, attempts = SafeBackTestEngineAdapter(config.repo_root).evaluate_candidate(
        config, _candidate()
    )
    assert evaluation is not None, [a.__dict__ for a in attempts]
    return evaluation


def test_open_position_is_marked_into_return_but_is_not_a_trade():
    bars = _random_walk(OPEN_SEED)
    signals, result = _engine_run(bars)

    last = result.equity_curve.iloc[-1]
    assert last["position_qty"] > 0, "this seed must end holding, or the test is vacuous"

    marked = last["cash"] + last["position_qty"] * bars["close"].iloc[-1]
    assert result.final_equity == pytest.approx(marked)
    assert result.total_return_pct == pytest.approx(
        (marked / result.initial_cash - 1.0) * 100.0
    )
    # The return is more than the completed trades account for.
    assert result.final_equity - result.initial_cash != pytest.approx(
        sum(trade.pnl for trade in result.trades)
    )

    assert result.trade_count == len(result.trades)
    buys_filled = result.filled_buy_signal_count
    assert result.trade_count == buys_filled - 1



def test_frame_ending_open_is_warned_and_not_rejected_for_it(monkeypatch, repo_root):
    bars = _random_walk(OPEN_SEED)
    _, result = _engine_run(bars)

    evaluation = _evaluate(monkeypatch, repo_root, bars)
    symbol_result = evaluation.symbol_results[0]

    (warning,) = [w for w in symbol_result.warnings if w.startswith("open_position:")]
    assert f"bars_held={_bars_since_last_flat(result)} " in warning
    assert "final bar" in warning
    assert f"AMD:{warning}" in evaluation.warnings
    assert symbol_result.data_quality == "WARN"
    assert symbol_result.total_return == pytest.approx(
        result.total_return_pct / 100.0, abs=1e-6
    )
    assert not any("open" in reason for reason in evaluation.rejection_reasons)


def test_frame_with_every_entry_closed_has_no_open_position_warning(
    monkeypatch, repo_root
):
    bars = _random_walk(CLOSED_SEED)
    _, result = _engine_run(bars)
    assert result.trade_count > 0
    assert result.equity_curve["position_qty"].iloc[-1] == 0

    symbol_result = _evaluate(monkeypatch, repo_root, bars).symbol_results[0]

    assert not any(w.startswith("open_position:") for w in symbol_result.warnings)
    assert symbol_result.data_quality == "PASS"


def test_bars_held_counts_from_a_same_bar_re_entry():
    """An exit and re-entry on one bar never shows a flat row in between."""
    bars = _random_walk(OPEN_SEED).head(30)
    signals = [
        SimpleNamespace(index=index, side=side)
        for index, side in [(4, "BUY"), (19, "SELL"), (19, "BUY")]
    ]
    result = BackTestEngine().run(bars, signals)
    assert result.trade_count == 1

    parsed, _ = parse_core_backtest_result(result, symbol="AMD")

    # next_open execution: re-entered on bar 20, last bar is 29.
    assert any(w.startswith("open_position:bars_held=9 ") for w in parsed.warnings)
