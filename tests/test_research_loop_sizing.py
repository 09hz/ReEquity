"""Real evaluations must size positions, or every return is ~0%.

bd ReEquity-7ti.10. A defect introduced by the 7ti.1 two-stage wiring itself:
``_run_two_stage`` called ``BackTestEngine.run(bars, signals)`` with no sizing
arguments, so the engine used its defaults — ``initial_cash=100_000`` and
``quantity=1``. Every real evaluation therefore bought ONE SHARE and reported a
return near zero.

MEASURED on 502 bars of real AMD daily data, same 16 trades from the same
signals:

    quantity=1 (the default)      total_return_pct   0.0395
    max_affordable_shares         total_return_pct  43.7921
    percent_cash_exposure 95%     total_return_pct  41.6504

Three decimal orders of magnitude. The consequence was not a cosmetic one: a
real-mode run over all five families produced ~0.02% returns for the four
genuinely-evaluated families while the inexpressible fifth fell back to the
proxy and reported 19%. The fabricated result outranked every real one, and
``aggregate_non_positive_return`` / ``aggregate_low_sharpe`` would reject real
strategies for a sizing artefact rather than for performance.

Sizing is therefore part of the evaluation contract, not an engine default to
inherit silently.
"""
from __future__ import annotations

import pandas as pd
import pytest

from core.BackTestEngine import BackTestEngine
from core.StrategyEngine import StrategyEngine
from services.research_loop import backtest_engine_adapter as adapter_module
from services.research_loop.backtest_engine_adapter import SafeBackTestEngineAdapter
from services.research_loop.bars_adapter import BarsPayload
from services.research_loop.models import ResearchLoopConfig
from services.research_loop.strategy_candidate_generator import generate_strategy_candidates
from services.research_loop.strategy_script_builder import build_strategy_script


@pytest.fixture
def with_fixture_bars(monkeypatch, bars):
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
    return bars


def _config(repo_root, **overrides) -> ResearchLoopConfig:
    base = dict(
        symbols=["AMD"],
        max_candidates=5,
        repo_root=str(repo_root),
        evaluation_mode="hybrid_safe",
        min_trades=1,
    )
    base.update(overrides)
    return ResearchLoopConfig(**base)


def _candidate(config, family="momentum_breakout"):
    return {c.strategy_family: c for c in generate_strategy_candidates(config)}[family]


def test_config_exposes_sizing_with_sensible_defaults(repo_root):
    """Sizing must be explicit in the research config, not an engine default."""
    config = _config(repo_root)

    assert config.initial_cash > 0
    assert config.sizing_mode in {
        "fixed_quantity",
        "max_affordable_shares",
        "percent_cash_exposure",
    }
    assert config.sizing_mode != "fixed_quantity", (
        "the default must not be fixed_quantity: with quantity=1 against "
        "initial_cash=100000 every return is ~0% (bd ReEquity-7ti.10)"
    )
    assert 0 < config.cash_exposure_pct <= 100


def test_real_evaluation_is_not_pinned_to_the_one_share_return(
    repo_root, with_fixture_bars
):
    """The regression guard: the adapter must not inherit quantity=1.

    Asserted against the engine's OWN one-share result rather than a magic
    number, so the test keeps meaning if the fixture changes.
    """
    config = _config(repo_root)
    candidate = _candidate(config)

    built = build_strategy_script(candidate, bar_count=len(with_fixture_bars))
    signals = StrategyEngine().run(built.script, with_fixture_bars).signals
    assert signals, "fixture produced no signals; this test would be vacuous"

    one_share = BackTestEngine().run(with_fixture_bars, signals)
    assert one_share.trade_count > 0

    evaluation, attempts = SafeBackTestEngineAdapter(config.repo_root).evaluate_candidate(
        config, candidate
    )
    assert evaluation is not None, [a.__dict__ for a in attempts]

    actual = evaluation.symbol_results[0]
    assert actual.trade_count == one_share.trade_count, (
        "same signals should give the same trade count; only sizing differs"
    )
    assert actual.total_return != pytest.approx(one_share.total_return_pct / 100.0), (
        f"the adapter is still using the engine's one-share default "
        f"(return {actual.total_return}); sizing is not being passed through"
    )


def test_sizing_config_actually_reaches_the_engine(repo_root, with_fixture_bars):
    """Changing the config must change the result, or the knob is inert."""
    candidate = _candidate(_config(repo_root))

    low = _config(repo_root, cash_exposure_pct=10.0, sizing_mode="percent_cash_exposure")
    high = _config(repo_root, cash_exposure_pct=95.0, sizing_mode="percent_cash_exposure")

    low_eval, _ = SafeBackTestEngineAdapter(low.repo_root).evaluate_candidate(low, candidate)
    high_eval, _ = SafeBackTestEngineAdapter(high.repo_root).evaluate_candidate(high, candidate)

    assert low_eval is not None and high_eval is not None
    low_return = low_eval.symbol_results[0].total_return
    high_return = high_eval.symbol_results[0].total_return

    assert low_return != pytest.approx(high_return), (
        f"cash_exposure_pct had no effect ({low_return} vs {high_return}); "
        "the sizing arguments are not reaching BackTestEngine.run"
    )


def test_initial_cash_is_honoured(repo_root, with_fixture_bars):
    """A different account size must produce a different absolute outcome."""
    candidate = _candidate(_config(repo_root))

    small = _config(repo_root, initial_cash=5_000.0)
    large = _config(repo_root, initial_cash=500_000.0)

    small_eval, _ = SafeBackTestEngineAdapter(small.repo_root).evaluate_candidate(small, candidate)
    large_eval, _ = SafeBackTestEngineAdapter(large.repo_root).evaluate_candidate(large, candidate)

    assert small_eval is not None and large_eval is not None

    # A 5k account cannot buy the same share count as a 500k account, so at
    # least one of return or trade count must differ.
    assert (
        small_eval.symbol_results[0].total_return
        != pytest.approx(large_eval.symbol_results[0].total_return)
    ) or (
        small_eval.symbol_results[0].trade_count
        != large_eval.symbol_results[0].trade_count
    ), "initial_cash appears to be ignored"


def test_unfilled_signals_are_surfaced_as_a_warning(repo_root, with_fixture_bars):
    """Full-exposure sizing can leave entries unfilled; say so.

    The engine tracks unfilled_signal_count and fill_rate_pct. If sizing leaves
    signals unfilled, the result is a partially-executed strategy and the
    reader must be able to tell.
    """
    config = _config(repo_root, sizing_mode="percent_cash_exposure", cash_exposure_pct=100.0)
    candidate = _candidate(config)

    evaluation, _ = SafeBackTestEngineAdapter(config.repo_root).evaluate_candidate(
        config, candidate
    )
    assert evaluation is not None

    warnings = evaluation.symbol_results[0].warnings
    assert any("fill" in w.lower() or "sizing" in w.lower() for w in warnings), (
        f"no sizing/fill provenance in the result warnings: {warnings}"
    )
