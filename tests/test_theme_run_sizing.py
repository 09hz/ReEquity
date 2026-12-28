"""A Theme run sizes positions, or every return is ~0%.

bd ReEquity-7ti.10, ported to Auto Lab's Theme run mode (bd ReEquity-3d0.7).
``BackTestEngine.run`` defaults to ``quantity=1``, which buys ONE SHARE against
the initial cash. Measured on 502 bars of real AMD data, the same 16 trades
returned 0.0395% at one share versus 41.65% at 95% cash exposure. Inheriting
that default made every real evaluation look worthless.

A Theme run sizes through Auto Lab's ``sizing.apply_simulation_sizing_to_candidate``
with the capital assumptions from the Auto Lab tab.
"""

from __future__ import annotations

import dataclasses

import pytest
from theme_run_support import theme_config

from core.BackTestEngine import BackTestEngine
from core.StrategyEngine import StrategyEngine
from services.ai.auto_lab_orchestrator.theme_candidates import generate_theme_candidates
from services.ai.auto_lab_orchestrator.theme_evaluation import evaluate_theme_candidate
from services.ai.auto_lab_orchestrator.theme_scripts import build_strategy_script


def _config(tmp_path, **overrides):
    return dataclasses.replace(theme_config(tmp_path, ["AMD"]), rolling_windows=0, **overrides)


def _candidate(family="momentum_breakout"):
    return {
        c.family: c for c in generate_theme_candidates(theme="t", symbols=["AMD"], max_candidates=5)
    }[family]


def _run(config, bars):
    evaluation = evaluate_theme_candidate(config, _candidate(), {"AMD": bars})
    assert evaluation.symbol_results, evaluation.rejection_reasons
    return evaluation.symbol_results[0]


def test_config_exposes_sizing_with_sensible_defaults(tmp_path):
    config = _config(tmp_path)

    assert config.initial_cash > 0
    assert config.sizing_mode in {
        "fixed_quantity",
        "max_affordable_shares",
        "percent_cash_exposure",
    }
    assert config.sizing_mode != "fixed_quantity", (
        "the default must not be fixed_quantity: one share against the initial cash "
        "makes every return ~0% (bd ReEquity-7ti.10)"
    )
    assert 0 < config.cash_exposure_pct <= 100


def test_real_evaluation_is_not_pinned_to_the_one_share_return(tmp_path, bars):
    """Asserted against the engine's OWN one-share result rather than a magic number."""
    config = _config(tmp_path)
    built = build_strategy_script(_candidate(), bar_count=len(bars))
    signals = StrategyEngine().run(built.script, bars).signals
    assert signals, "fixture produced no signals; this test would be vacuous"
    one_share = BackTestEngine().run(bars, signals, initial_cash=config.initial_cash)
    assert one_share.trade_count > 0

    actual = _run(config, bars)

    assert actual.trade_count == one_share.trade_count, (
        "same signals should give the same trade count"
    )
    assert actual.total_return != pytest.approx(one_share.total_return_pct / 100.0, abs=1e-4), (
        f"the Theme run is still using the engine's one-share default (return {actual.total_return})"
    )


def test_sizing_config_actually_reaches_the_engine(tmp_path, bars):
    """Changing the config must change the result, or the knob is inert."""
    low = _run(_config(tmp_path, cash_exposure_pct=10.0), bars)
    high = _run(_config(tmp_path, cash_exposure_pct=95.0), bars)

    assert low.total_return != pytest.approx(high.total_return), (
        f"cash_exposure_pct had no effect ({low.total_return} vs {high.total_return})"
    )


def test_initial_cash_is_honoured(tmp_path, bars):
    small = _run(_config(tmp_path, initial_cash=5_000.0, target_cash=10_000.0), bars)
    large = _run(_config(tmp_path, initial_cash=500_000.0, target_cash=1_000_000.0), bars)

    assert (small.total_return != pytest.approx(large.total_return)) or (
        small.trade_count != large.trade_count
    ), "initial_cash appears to be ignored"


def test_sizing_and_fill_provenance_are_surfaced(tmp_path, bars):
    """Full-exposure sizing can leave entries unfilled; the result must say how it was sized."""
    result = _run(_config(tmp_path, cash_exposure_pct=100.0), bars)

    assert any(w.startswith("sizing:percent_cash_exposure") for w in result.warnings), (
        result.warnings
    )
    assert any(w.startswith("fill_rate_pct:") for w in result.warnings), result.warnings
