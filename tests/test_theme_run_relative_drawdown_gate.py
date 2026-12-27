"""The Theme run drawdown gate is relative to each symbol's buy-and-hold.

bd ReEquity-e0i, owner decision 2026-12-27; carried into Auto Lab's Theme run
mode by bd ReEquity-3d0.7. A symbol passes the drawdown check when the
strategy's max drawdown is no worse than 75% of THAT symbol's own buy-and-hold
max drawdown over the same bars the strategy was evaluated on:

    buy-and-hold -0.60  ->  limit -0.45
    strategy     -0.40  ->  passes
    strategy     -0.50  ->  fails

It replaced a fixed ``max_drawdown_limit=-0.20`` applied to the WORST symbol.
The aggregate check rejects when ANY symbol breaches ITS OWN limit, and the
same limit is handed to Auto Lab's scorecard so no absolute cap returns
through the scorer.
"""

from __future__ import annotations

import dataclasses

import pandas as pd
import pytest
from theme_run_support import theme_config

from services.ai.auto_lab_orchestrator.drawdown_gate import (
    DRAWDOWN_LIMIT_FLOOR,
    buy_and_hold_max_drawdown,
    relative_drawdown_limit,
)
from services.ai.auto_lab_orchestrator.theme_candidates import generate_theme_candidates
from services.ai.auto_lab_orchestrator.theme_evaluation import (
    decide_theme_candidate,
    evaluate_theme_candidate,
)
from services.ai.auto_lab_orchestrator.theme_models import ThemeRunConfig, ThemeSymbolResult
from services.ai.auto_lab_orchestrator.theme_reports import build_theme_report_markdown


def _config(symbols: list[str] | None = None) -> ThemeRunConfig:
    return ThemeRunConfig(symbols=symbols or ["AAPL", "TSLA"], min_trades=10)


def _result(symbol: str, *, max_drawdown: float, buy_hold: float | None) -> ThemeSymbolResult:
    """A symbol result that passes every gate except, possibly, drawdown."""
    return ThemeSymbolResult(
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
        score=75.0,
        research_pass=True,
    )


def _evaluate(config, results):
    candidate = generate_theme_candidates(
        theme=config.theme, symbols=config.symbols, max_candidates=1
    )[0]
    return decide_theme_candidate(config, candidate, results)


# --- the owner's worked example, both ways ---------------------------------


def test_limit_is_75_percent_of_buy_and_hold():
    assert relative_drawdown_limit(-0.60, 0.75) == pytest.approx(-0.45)


def test_strategy_at_minus_40_passes_against_buy_and_hold_minus_60():
    evaluation = _evaluate(_config(["AMD"]), [_result("AMD", max_drawdown=-0.40, buy_hold=-0.60)])

    assert evaluation.status == "PASS", evaluation.rejection_reasons
    assert evaluation.universe_metrics["pass_symbols"] == ["AMD"]
    assert evaluation.symbol_results[0].drawdown_limit == pytest.approx(-0.45)


def test_strategy_at_minus_50_fails_against_buy_and_hold_minus_60():
    evaluation = _evaluate(_config(["AMD"]), [_result("AMD", max_drawdown=-0.50, buy_hold=-0.60)])

    assert evaluation.status == "REJECT"
    assert "relative_drawdown_limit_breach" in evaluation.rejection_reasons
    assert evaluation.universe_metrics["pass_symbols"] == []
    assert "relative_drawdown_limit_breach" in evaluation.symbol_results[0].warnings


# --- the case that motivated the decision ----------------------------------


def test_high_beta_symbol_failing_absolute_minus_20_passes_relative():
    """TSLA -0.35 is worse than the old -0.20 cap but well inside 75% of -0.70."""
    evaluation = _evaluate(
        _config(),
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
    evaluation = _evaluate(
        _config(),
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

    evaluation = _evaluate(_config(["UP"]), [_result("UP", max_drawdown=-0.04, buy_hold=0.0)])
    assert evaluation.status == "PASS", evaluation.rejection_reasons


def test_missing_buy_and_hold_reference_is_rejected_not_waved_through():
    evaluation = _evaluate(_config(["AMD"]), [_result("AMD", max_drawdown=-0.01, buy_hold=None)])

    assert evaluation.status == "REJECT"
    assert "drawdown_reference_missing" in evaluation.rejection_reasons


def test_absolute_limit_setting_is_gone():
    """One concept, one setting (AGENTS.md rule 6)."""
    config = ThemeRunConfig()
    assert not hasattr(config, "max_drawdown_limit")
    assert config.max_drawdown_vs_buy_hold == pytest.approx(0.75)


# --- buy-and-hold comes from the bars the strategy ran on --------------------


def test_buy_and_hold_drawdown_from_closes():
    closes = pd.DataFrame(
        {"open": 1, "high": 1, "low": 1, "close": [100.0, 120.0, 60.0, 90.0, 130.0]}
    )
    assert buy_and_hold_max_drawdown(closes) == pytest.approx(-0.5)


def test_real_run_records_buy_and_hold_from_the_same_bars(tmp_path, bars):
    config = theme_config(tmp_path, ["AMD"])
    candidate = {
        c.family: c
        for c in generate_theme_candidates(theme=config.theme, symbols=["AMD"], max_candidates=5)
    }["trend_pullback"]

    evaluation = evaluate_theme_candidate(config, candidate, {"AMD": bars})

    assert evaluation.aggregate_metrics["evaluation_source"] == "real_backtest_engine_adapter"
    close = bars["close"].astype(float)
    expected = float((close / close.cummax() - 1.0).min())
    row = evaluation.symbol_results[0]
    assert row.buy_hold_max_drawdown == pytest.approx(expected, abs=1e-6)
    assert row.drawdown_limit == pytest.approx(min(0.75 * expected, DRAWDOWN_LIMIT_FLOOR), abs=1e-6)


def test_the_scorecard_is_held_to_the_relative_limit_not_a_fixed_cap(tmp_path, bars, monkeypatch):
    """Auto Lab's scorecard sees the symbol's relative limit as its drawdown cap.

    Its own default is a fixed 30%; if that leaked through, a strategy inside
    its relative limit could still fail research_pass on drawdown.
    """
    from services.ai.auto_lab_orchestrator import theme_evaluation

    seen: list[float] = []
    real_score = theme_evaluation.score_strategy_result

    def recording(result, goal):
        seen.append(goal.max_drawdown_pct)
        return real_score(result, goal)

    monkeypatch.setattr(theme_evaluation, "score_strategy_result", recording)
    config = dataclasses.replace(theme_config(tmp_path, ["AMD"]), rolling_windows=0)
    candidate = generate_theme_candidates(theme=config.theme, symbols=["AMD"], max_candidates=1)[0]

    evaluation = evaluate_theme_candidate(config, candidate, {"AMD": bars})

    limit = evaluation.symbol_results[0].drawdown_limit
    assert seen == [pytest.approx(abs(limit) * 100.0)]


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
    markdown = build_theme_report_markdown(
        {
            "run_id": "x",
            "config": config.to_dict(),
            "evaluations": [evaluation.to_dict()],
            "survivors": [],
        }
    )

    assert "B&H max DD" in markdown
    assert "DD limit" in markdown
    assert "-0.7" in markdown and "-0.525" in markdown
    assert "max_drawdown_vs_buy_hold" in markdown or "0.75" in markdown
