"""The Research Loop drawdown gate is relative to each symbol's buy-and-hold.

bd ReEquity-e0i, owner decision 2026-12-27. A symbol passes the drawdown check
when the strategy's max drawdown is no worse than 75% of THAT symbol's own
buy-and-hold max drawdown over the same bars the strategy was evaluated on:

    buy-and-hold -0.60  ->  limit -0.45
    strategy     -0.40  ->  passes
    strategy     -0.50  ->  fails

It replaced a fixed ``max_drawdown_limit=-0.20`` applied to the WORST symbol,
which rejected every long-only family whenever the universe held one high-beta
name (TSLA, MU) while the same families passed on AAPL,MSFT. The aggregate
check now rejects when ANY symbol breaches ITS OWN limit, so a calm symbol
that draws down nearly as much as its buy-and-hold still fails even when a
volatile one carries the worst absolute number.
"""

from __future__ import annotations

import pandas as pd
import pytest

from services.research_loop import backtest_engine_adapter as adapter_module
from services.research_loop.backtest_engine_adapter import (
    SafeBackTestEngineAdapter,
    build_evaluation_from_symbol_results,
)
from services.research_loop.bars_adapter import BarsPayload
from services.research_loop.drawdown_gate import (
    DRAWDOWN_LIMIT_FLOOR,
    buy_and_hold_max_drawdown,
    relative_drawdown_limit,
)
from services.research_loop.models import ResearchLoopConfig, SymbolBacktestResult
from services.research_loop.orchestrator import _build_report_markdown
from services.research_loop.scoring import score_candidate
from services.research_loop.strategy_candidate_generator import generate_strategy_candidates


def _config(symbols: list[str] | None = None) -> ResearchLoopConfig:
    return ResearchLoopConfig(
        symbols=symbols or ["AAPL", "TSLA"], min_trades=10, min_sharpe=0.25, repo_root="."
    )


def _result(symbol: str, *, max_drawdown: float, buy_hold: float | None) -> SymbolBacktestResult:
    """A symbol result that passes every gate except, possibly, drawdown."""
    return SymbolBacktestResult(
        symbol=symbol,
        total_return=0.25,
        sharpe=1.2,
        max_drawdown=max_drawdown,
        win_rate=0.55,
        trade_count=20,
        profit_factor=1.8,
        data_quality="PASS",
        warnings=[],
        buy_hold_max_drawdown=buy_hold,
    )


def _evaluate(config, results):
    candidate = generate_strategy_candidates(config)[0]
    return build_evaluation_from_symbol_results(
        config=config,
        candidate=candidate,
        symbol_results=results,
        evaluation_source="real_backtest_engine_adapter",
    )


# --- the owner's worked example, both ways ---------------------------------


def test_limit_is_75_percent_of_buy_and_hold():
    assert relative_drawdown_limit(-0.60, 0.75) == pytest.approx(-0.45)


def test_strategy_at_minus_40_passes_against_buy_and_hold_minus_60():
    config = _config(symbols=["AMD"])
    evaluation = _evaluate(config, [_result("AMD", max_drawdown=-0.40, buy_hold=-0.60)])

    assert evaluation.status == "PASS", evaluation.rejection_reasons
    assert evaluation.universe_metrics["pass_symbols"] == ["AMD"]
    row = evaluation.symbol_results[0]
    assert row.drawdown_limit == pytest.approx(-0.45)


def test_strategy_at_minus_50_fails_against_buy_and_hold_minus_60():
    config = _config(symbols=["AMD"])
    evaluation = _evaluate(config, [_result("AMD", max_drawdown=-0.50, buy_hold=-0.60)])

    assert evaluation.status == "REJECT"
    assert "relative_drawdown_limit_breach" in evaluation.rejection_reasons
    assert evaluation.universe_metrics["pass_symbols"] == []
    assert "relative_drawdown_limit_breach" in evaluation.symbol_results[0].warnings


# --- the case that motivated the decision ----------------------------------


def test_high_beta_symbol_failing_absolute_minus_20_passes_relative():
    """TSLA -0.35 is worse than the old -0.20 cap but well inside 75% of -0.70."""
    config = _config()
    evaluation = _evaluate(
        config,
        [
            _result("AAPL", max_drawdown=-0.15, buy_hold=-0.30),
            _result("TSLA", max_drawdown=-0.35, buy_hold=-0.70),
        ],
    )

    assert evaluation.aggregate_metrics["worst_drawdown"] < -0.20  # would have failed before
    assert evaluation.status == "PASS", evaluation.rejection_reasons
    assert sorted(evaluation.universe_metrics["pass_symbols"]) == ["AAPL", "TSLA"]


def test_aggregate_rejects_when_one_symbol_breaches_its_own_limit():
    """AAPL breaches (-0.25 vs limit -0.225) even though TSLA has the worst DD."""
    config = _config()
    evaluation = _evaluate(
        config,
        [
            _result("AAPL", max_drawdown=-0.25, buy_hold=-0.30),
            _result("TSLA", max_drawdown=-0.35, buy_hold=-0.70),
        ],
    )

    assert evaluation.status == "REJECT"
    assert "relative_drawdown_limit_breach" in evaluation.rejection_reasons
    assert evaluation.universe_metrics["pass_symbols"] == ["TSLA"]
    gate = {row["symbol"]: row for row in evaluation.aggregate_metrics["drawdown_gate"]}
    assert gate["AAPL"]["passes"] is False
    assert gate["TSLA"]["passes"] is True


# --- edge cases ------------------------------------------------------------


def test_monotonic_rise_floors_the_limit_instead_of_demanding_zero_drawdown():
    assert relative_drawdown_limit(0.0, 0.75) == DRAWDOWN_LIMIT_FLOOR
    assert DRAWDOWN_LIMIT_FLOOR == pytest.approx(-0.05)

    config = _config(symbols=["UP"])
    evaluation = _evaluate(config, [_result("UP", max_drawdown=-0.04, buy_hold=0.0)])
    assert evaluation.status == "PASS", evaluation.rejection_reasons


def test_missing_buy_and_hold_reference_is_rejected_not_waved_through():
    config = _config(symbols=["AMD"])
    evaluation = _evaluate(config, [_result("AMD", max_drawdown=-0.01, buy_hold=None)])

    assert evaluation.status == "REJECT"
    assert "drawdown_reference_missing" in evaluation.rejection_reasons


def test_absolute_limit_setting_is_gone():
    """One concept, one setting (AGENTS.md rule 6)."""
    config = ResearchLoopConfig()
    assert not hasattr(config, "max_drawdown_limit")
    assert config.max_drawdown_vs_buy_hold == pytest.approx(0.75)


# --- buy-and-hold comes from the bars the strategy ran on --------------------


def test_buy_and_hold_drawdown_from_closes():
    closes = pd.DataFrame(
        {"open": 1, "high": 1, "low": 1, "close": [100.0, 120.0, 60.0, 90.0, 130.0]}
    )
    assert buy_and_hold_max_drawdown(closes) == pytest.approx(-0.5)


def test_real_adapter_records_buy_and_hold_from_the_same_bars(monkeypatch, repo_root, bars):
    def _fake(repo_root, symbol, timeframe="1d", max_rows=5000, allow_synthetic=False):
        return BarsPayload(
            symbol=symbol,
            timeframe="1d",
            source_path="tests/fixtures/bars_deterministic.csv",
            row_count=len(bars),
            columns=list(bars.columns),
            engine_input=bars,
            note="loaded_from_csv",
        )

    monkeypatch.setattr(adapter_module, "build_engine_bars", _fake)
    config = ResearchLoopConfig(
        symbols=["AMD"], repo_root=str(repo_root), evaluation_mode="hybrid_safe", min_trades=1
    )
    candidate = {c.strategy_family: c for c in generate_strategy_candidates(config)}[
        "trend_pullback"
    ]

    evaluation, attempts = SafeBackTestEngineAdapter(config.repo_root).evaluate_candidate(
        config, candidate
    )

    assert evaluation is not None, [a.__dict__ for a in attempts]
    close = bars["close"].astype(float)
    expected = float((close / close.cummax() - 1.0).min())
    row = evaluation.symbol_results[0]
    assert row.buy_hold_max_drawdown == pytest.approx(expected, abs=1e-6)
    assert row.drawdown_limit == pytest.approx(min(0.75 * expected, DRAWDOWN_LIMIT_FLOOR), abs=1e-6)


# --- proxy path ------------------------------------------------------------


def test_proxy_symbols_carry_a_deterministic_buy_and_hold_and_limit():
    config = ResearchLoopConfig(symbols=["AMD", "NVDA", "SMH"], evaluation_mode="proxy")
    candidates = generate_strategy_candidates(config)

    first = score_candidate(config, candidates[0])
    again = score_candidate(config, candidates[0])
    other = score_candidate(config, candidates[1])

    for row in first.symbol_results:
        assert row.buy_hold_max_drawdown is not None and row.buy_hold_max_drawdown < 0
        assert row.drawdown_limit == pytest.approx(
            relative_drawdown_limit(row.buy_hold_max_drawdown, 0.75)
        )
        breached = row.max_drawdown < row.drawdown_limit
        assert ("relative_drawdown_limit_breach" in row.warnings) is breached
    assert [r.buy_hold_max_drawdown for r in first.symbol_results] == [
        r.buy_hold_max_drawdown for r in again.symbol_results
    ]
    # Buy-and-hold belongs to the symbol, not the strategy.
    assert [r.buy_hold_max_drawdown for r in first.symbol_results] == [
        r.buy_hold_max_drawdown for r in other.symbol_results
    ]


# --- visibility --------------------------------------------------------------


def test_report_shows_buy_and_hold_drawdown_and_limit_per_symbol():
    config = _config()
    evaluation = _evaluate(
        config,
        [
            _result("AAPL", max_drawdown=-0.25, buy_hold=-0.30),
            _result("TSLA", max_drawdown=-0.35, buy_hold=-0.70),
        ],
    )
    markdown = _build_report_markdown(
        {
            "loop_id": "x",
            "config": config.to_dict(),
            "evaluations": [evaluation.to_dict()],
            "survivors": [],
        }
    )

    assert "B&H max DD" in markdown
    assert "DD limit" in markdown
    assert "-0.7" in markdown and "-0.525" in markdown
    assert "max_drawdown_vs_buy_hold" in markdown or "0.75" in markdown
