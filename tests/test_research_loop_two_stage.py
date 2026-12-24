"""The adapter must run the real two-stage pipeline, or skip honestly.

bd ReEquity-7ti.1. ``BackTestEngine.run(bars, signals, ...)`` needs BOTH a bar
frame and a list of ``StrategySignal``. ``_build_safe_kwargs`` fills arguments
by NAME and can supply neither, so it always bailed with "required parameter
not supported: bars" and ``evaluation_pipeline`` fell through to the proxy.

The fix is a two-stage path: build a script from the candidate, run
``StrategyEngine`` on the bars to get signals, then run ``BackTestEngine`` with
bars + signals. The generic name-matching path is kept for FOREIGN engines
whose ``run()`` happens to take bars as a plain argument (which is what
``self_test_v24_9_5``'s fake engine exercises).

The skip cases matter as much as the success case. Every one of them used to
end in a silent proxy fallback labelled as a real result:

  * no data for the symbol -> skip, never synthetic bars (bd ReEquity-7ti.6)
  * family not expressible -> skip, never a fabricated script
  * script produced no signals -> skip, never a 0-trade "real" evaluation

That last one is subtle and is why ``test_zero_signals_is_a_skip_not_a_real_
evaluation`` exists: a 0-trade evaluation is scored, rejected for
"aggregate_too_few_trades" and filed as evidence, which reads as "this strategy
was tested and lost" when the truth is "nothing was ever executed".
"""
from __future__ import annotations

import pandas as pd
import pytest

from services.research_loop import backtest_engine_adapter as adapter_module
from services.research_loop.backtest_engine_adapter import SafeBackTestEngineAdapter
from services.research_loop.bars_adapter import BarsPayload
from services.research_loop.models import ResearchLoopConfig
from services.research_loop.strategy_candidate_generator import generate_strategy_candidates


def _payload(frame: pd.DataFrame, symbol: str = "AMD") -> BarsPayload:
    return BarsPayload(
        symbol=symbol,
        timeframe="1d",
        source_path="tests/fixtures/bars_deterministic.csv",
        row_count=len(frame),
        columns=list(frame.columns),
        engine_input=frame,
        note="loaded_from_csv",
    )


@pytest.fixture
def config(repo_root) -> ResearchLoopConfig:
    return ResearchLoopConfig(
        symbols=["AMD"],
        max_candidates=5,
        repo_root=str(repo_root),
        evaluation_mode="hybrid_safe",
        min_trades=1,
    )


@pytest.fixture
def candidates(config) -> dict:
    return {c.strategy_family: c for c in generate_strategy_candidates(config)}


@pytest.fixture
def with_fixture_bars(monkeypatch, bars):
    """Serve the committed fixture as the symbol's bars.

    Patched rather than written into the repo: bars discovery has its own tests
    (test_research_loop_bars_adapter.py), and writing a CSV into Live/data/
    would pollute the real catalog this suite deliberately protects.
    """
    def _fake(repo_root, symbol, timeframe="1d", max_rows=5000, allow_synthetic=False):
        return _payload(bars, symbol=symbol)

    monkeypatch.setattr(adapter_module, "build_engine_bars", _fake)
    return bars


def test_real_two_stage_pipeline_produces_a_real_evaluation(
    config, candidates, with_fixture_bars
):
    """The headline fix: a genuine engine-backed evaluation with real trades."""
    adapter = SafeBackTestEngineAdapter(config.repo_root)

    evaluation, attempts = adapter.evaluate_candidate(config, candidates["trend_pullback"])

    assert evaluation is not None, (
        "adapter still cannot reach the real engine; attempts:\n"
        + "\n".join(f"  {a.name}:{a.status}:{a.message}" for a in attempts)
    )
    assert evaluation.aggregate_metrics["evaluation_source"] == "real_backtest_engine_adapter"
    assert evaluation.symbol_results
    assert evaluation.symbol_results[0].trade_count > 0, (
        "a real evaluation with zero trades means the signals never reached the "
        "backtest engine"
    )
    # Units: a fraction, not the engine's percentage (see parse_core_backtest_result).
    assert -1.0 <= evaluation.symbol_results[0].max_drawdown <= 0.0


def test_the_pipeline_actually_used_both_engines(config, candidates, with_fixture_bars):
    """Guard against a 'real' result that secretly came from the generic path."""
    adapter = SafeBackTestEngineAdapter(config.repo_root)

    evaluation, attempts = adapter.evaluate_candidate(config, candidates["momentum_breakout"])

    assert evaluation is not None
    passes = [a for a in attempts if a.status == "pass"]
    assert passes, f"no attempt recorded a pass: {[a.__dict__ for a in attempts]}"
    assert any("two_stage" in a.name or "StrategyEngine" in a.message for a in passes), (
        "the two-stage path left no trace in the attempt log, so a reader "
        f"cannot tell how the result was produced: {[a.__dict__ for a in passes]}"
    )


def test_no_data_is_a_skip_and_never_synthetic(monkeypatch, config, candidates):
    """bd ReEquity-7ti.6: no bars must mean no evaluation."""
    monkeypatch.setattr(
        adapter_module,
        "build_engine_bars",
        lambda *a, **k: None,
    )
    adapter = SafeBackTestEngineAdapter(config.repo_root)

    evaluation, attempts = adapter.evaluate_candidate(config, candidates["trend_pullback"])

    assert evaluation is None, (
        "an evaluation was produced for a symbol with no data; if this is "
        "synthetic bars wearing a 'real' label, that is exactly bd ReEquity-7ti.6"
    )
    messages = " ".join(a.message.lower() for a in attempts)
    assert "no bars" in messages or "no data" in messages, (
        f"the skip reason does not say the data was missing: "
        f"{[a.__dict__ for a in attempts]}"
    )


def test_inexpressible_family_is_a_skip_with_its_reason(
    config, candidates, with_fixture_bars
):
    """relative_strength_rotation cannot be scripted; it must not be faked."""
    adapter = SafeBackTestEngineAdapter(config.repo_root)

    evaluation, attempts = adapter.evaluate_candidate(
        config, candidates["relative_strength_rotation"]
    )

    assert evaluation is None
    messages = " ".join(a.message.lower() for a in attempts)
    assert "cross-sectional" in messages or "not expressible" in messages, (
        f"skip reason does not explain why: {[a.__dict__ for a in attempts]}"
    )


def test_zero_signals_is_a_skip_not_a_real_evaluation(
    config, candidates, with_fixture_bars
):
    """A script that fires nothing must not become a 0-trade 'real' result.

    The example is CONSTRUCTED, not borrowed. This used to use
    mean_reversion_guarded, whose shipped defaults were provably non-firing (bd
    ReEquity-7ti.7) -- and then 7ti.7 was fixed, which broke this test for a
    reason that had nothing to do with the behaviour it protects. A test of "the
    pipeline skips a zero-signal candidate" must not depend on some shipped
    family happening to be broken; an rsi_entry of 1 can never be reached by a
    bounded oscillator, so this candidate is non-firing by construction and
    stays that way no matter how the defaults are tuned.
    """
    import dataclasses

    base = candidates["mean_reversion_guarded"]
    candidate = dataclasses.replace(
        base,
        parameters={**base.parameters, "rsi_entry": 1, "rsi_exit": 2},
    )

    adapter = SafeBackTestEngineAdapter(config.repo_root)

    evaluation, attempts = adapter.evaluate_candidate(config, candidate)

    assert evaluation is None, (
        "a zero-signal candidate produced an evaluation; it will be scored and "
        "filed as a tested-and-rejected strategy"
    )
    messages = " ".join(a.message.lower() for a in attempts)
    assert "signal" in messages, (
        f"skip reason does not mention the absent signals: "
        f"{[a.__dict__ for a in attempts]}"
    )


def test_generic_path_can_still_supply_bars_to_a_foreign_engine(bars):
    """_build_safe_kwargs must handle a bars-shaped parameter.

    This is what self_test_v24_9_5's fake engine needs:
    ``run(bars, symbol, strategy_name, parameters, timeframe=..., simulation_only=...)``.
    """
    config = ResearchLoopConfig(symbols=["AMD"], repo_root=".")
    candidate = generate_strategy_candidates(config)[0]

    def fake_run(bars, symbol, strategy_name, parameters, timeframe="1d", simulation_only=True):
        return {}

    kwargs, reason = adapter_module._build_safe_kwargs(
        fake_run,
        config=config,
        candidate=candidate,
        symbol="AMD",
        bars_frame=bars,
    )

    assert kwargs is not None, f"bars still unsupported: {reason}"
    assert kwargs["bars"] is bars
    assert kwargs["symbol"] == "AMD"
    assert kwargs["simulation_only"] is True


@pytest.mark.parametrize("name", ["data", "df", "prices", "price_data", "ohlcv"])
def test_generic_path_recognises_the_other_bar_parameter_names(name, bars):
    """The bead calls for {bars, data, df, prices, price_data, ohlcv}."""
    config = ResearchLoopConfig(symbols=["AMD"], repo_root=".")
    candidate = generate_strategy_candidates(config)[0]

    scope: dict = {}
    exec(f"def fn({name}, symbol):\n    return {{}}", scope)

    kwargs, reason = adapter_module._build_safe_kwargs(
        scope["fn"],
        config=config,
        candidate=candidate,
        symbol="AMD",
        bars_frame=bars,
    )

    assert kwargs is not None, f"{name} unsupported: {reason}"
    assert kwargs[name] is bars
