"""A Theme run backtests on the real two-stage engine path, or says why not.

bd ReEquity-7ti.1, ported from the Research Loop's own adapter onto Auto Lab's
``CoreStrategyBacktestAdapter`` (bd ReEquity-3d0.7): a script built from the
candidate goes through ``StrategyEngine`` to signals, then ``BackTestEngine``
with bars + signals.

The skip cases matter as much as the success case. Each used to end in a
silent proxy fallback labelled as a real result:

  * family not expressible -> NOT_BACKTESTABLE, never a fabricated script
  * script produced no signals -> UNTESTED, never a 0-trade "real" evaluation
  * no data for a symbol -> the run is blocked (test_theme_run_no_real_bars_is_visible.py)

A 0-trade evaluation would be scored, rejected for too few trades and filed as
evidence - "tested and lost" - when nothing was ever executed.

Deleted with the Research Loop adapter, not ported: the tests of its
foreign-engine name-matching path (``_build_safe_kwargs``). Auto Lab's adapter
calls the project's engines directly and has no such path.
"""

from __future__ import annotations

import dataclasses

import pytest
from theme_run_support import theme_config

from core.BackTestEngine import BackTestEngine
from core.StrategyEngine import StrategyEngine
from services.ai.auto_lab_orchestrator.theme_candidates import generate_theme_candidates
from services.ai.auto_lab_orchestrator.theme_evaluation import evaluate_theme_candidate


@pytest.fixture
def config(tmp_path):
    return dataclasses.replace(theme_config(tmp_path, ["AMD"]), rolling_windows=0)


@pytest.fixture
def candidates(config) -> dict:
    return {
        c.family: c
        for c in generate_theme_candidates(theme=config.theme, symbols=["AMD"], max_candidates=5)
    }


def test_real_two_stage_pipeline_produces_a_real_evaluation(config, candidates, bars):
    evaluation = evaluate_theme_candidate(config, candidates["trend_pullback"], {"AMD": bars})

    assert evaluation.aggregate_metrics["evaluation_source"] == "real_backtest_engine_adapter"
    assert evaluation.symbol_results
    assert evaluation.symbol_results[0].trade_count > 0, (
        "a real evaluation with zero trades means the signals never reached the backtest engine"
    )
    assert -1.0 <= evaluation.symbol_results[0].max_drawdown <= 0.0
    assert evaluation.score is not None


def test_the_pipeline_actually_used_both_engines(config, candidates, bars, monkeypatch):
    """Guard against a 'real' result that came from anywhere else."""
    calls: list[str] = []
    strategy_run, backtest_run = StrategyEngine.run, BackTestEngine.run

    def counting_strategy(self, *args, **kwargs):
        calls.append("StrategyEngine")
        return strategy_run(self, *args, **kwargs)

    def counting_backtest(self, *args, **kwargs):
        calls.append("BackTestEngine")
        return backtest_run(self, *args, **kwargs)

    monkeypatch.setattr(StrategyEngine, "run", counting_strategy)
    monkeypatch.setattr(BackTestEngine, "run", counting_backtest)

    evaluation = evaluate_theme_candidate(config, candidates["momentum_breakout"], {"AMD": bars})

    assert evaluation.symbol_results
    assert calls == ["StrategyEngine", "BackTestEngine"]
    assert evaluation.aggregate_metrics["scripts"]["AMD"].strip(), (
        "the script that ran is not recorded"
    )


def test_inexpressible_family_is_not_backtestable_with_its_reason(config, candidates, bars):
    evaluation = evaluate_theme_candidate(
        config, candidates["relative_strength_rotation"], {"AMD": bars}
    )

    assert evaluation.status == "NOT_BACKTESTABLE"
    assert evaluation.symbol_results == []
    messages = " ".join([*evaluation.rejection_reasons, *evaluation.warnings]).lower()
    assert "cross-sectional" in messages and "not expressible" in messages


def test_zero_signals_is_untested_not_a_real_evaluation(config, candidates, bars):
    """An rsi_entry of 1 can never be reached by a bounded oscillator.

    Constructed on purpose rather than borrowed from a shipped family, so the
    test does not depend on some default happening to be broken.
    """
    base = candidates["mean_reversion_guarded"]
    candidate = dataclasses.replace(
        base, parameters={**base.parameters, "rsi_entry": 1, "rsi_exit": 2}
    )

    evaluation = evaluate_theme_candidate(config, candidate, {"AMD": bars})

    assert evaluation.status == "UNTESTED"
    assert evaluation.score is None
    assert evaluation.symbol_results == []
    assert "signal" in " ".join(evaluation.rejection_reasons).lower()


def test_rolling_windows_are_real_engine_runs(tmp_path, candidates, bars):
    """The walk-forward figures come from Auto Lab's rolling windows, not from Sharpe."""
    config = theme_config(tmp_path, ["AMD"], rolling_windows=3)

    evaluation = evaluate_theme_candidate(config, candidates["momentum_breakout"], {"AMD": bars})

    walk = evaluation.walk_forward_metrics
    assert walk["method"] == "auto_lab_rolling_windows_fixed_candidate"
    assert walk["window_count"] == 3
    assert walk["evaluation_source"] == "real_backtest_engine_adapter"
    assert evaluation.symbol_results[0].rolling["rolling_window_count"] == 3
