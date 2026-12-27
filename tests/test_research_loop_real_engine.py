"""The Research Loop must evaluate candidates with the REAL engines.

bd ReEquity-7ti.1. The loop was falling back to a deterministic proxy for four
independent reasons, all verified by execution on 2026-11-28:

  D1 ``bars_adapter.build_engine_bars().engine_input`` is a dict, not a
     DataFrame, so ``BackTestEngine.run`` could never consume it.
  D2 ``StrategyCandidate`` carries no script, and nothing turned a
     strategy_family + parameters into one, so ``StrategyEngine.run`` had
     nothing to run and would produce zero signals.
  D3 ``_parse_backtest_result`` could not read the project's own
     ``BacktestResult``: it searches ``total_return``/``max_drawdown``, the
     dataclass exposes ``total_return_pct``/``max_drawdown_pct``, and ``sharpe``
     does not exist on it at all.
  D4 ``build_engine_bars`` silently fabricates synthetic bars, which were then
     labelled as the highest-confidence "real" result (bd ReEquity-7ti.6).

UNITS — the trap this file exists to pin. ``BacktestResult.total_return_pct``
and ``max_drawdown_pct`` are PERCENTAGES (``BackTestEngine.py:329`` and
``:447`` both multiply by 100). The drawdown gate compares
``SymbolBacktestResult.max_drawdown`` against a FRACTION (a limit derived from
buy-and-hold drawdown, e.g. -0.45 meaning -45%). Passing the engine's value
through unconverted reads a -20% drawdown as -2000%, so every candidate would
be rejected for ``relative_drawdown_limit_breach`` and the loop would look
merely pessimistic rather than broken.
"""
from __future__ import annotations

import pandas as pd
import pytest

from core.BackTestEngine import BackTestEngine, BacktestResult
from core.StrategyEngine import StrategyEngine
from services.research_loop.backtest_engine_adapter import parse_core_backtest_result


SCRIPT = (
    "fast = ta.ema(close, 9)\n"
    "slow = ta.ema(close, 21)\n"
    "buy when ta.crossover(fast, slow)\n"
    "sell when ta.crossunder(fast, slow)\n"
)


@pytest.fixture
def real_result(bars: pd.DataFrame) -> BacktestResult:
    """A genuine BacktestResult from the real two-stage engine pipeline.

    Deliberately NOT a hand-built BacktestResult: the defect being fixed is
    that the parser disagreed with what the engine actually emits, so a
    fabricated input could reproduce my own misunderstanding instead of the
    engine's real output.
    """
    signals = StrategyEngine().run(SCRIPT, bars).signals
    assert signals, "fixture produced no signals; the parser test would be vacuous"
    result = BackTestEngine().run(bars, signals, initial_cash=100_000.0, quantity=10)
    assert result.trade_count > 0, "fixture produced no trades; nothing to parse"
    return result


def test_parses_the_projects_own_backtest_result(real_result):
    """The adapter must read a real BacktestResult rather than rejecting it."""
    parsed, message = parse_core_backtest_result(real_result, symbol="AMD")

    assert parsed is not None, (
        f"the project's own BacktestResult was not parseable: {message}. "
        "This is the D3 defect: the generic scraper looked for 'total_return' "
        "while the dataclass exposes 'total_return_pct'."
    )
    assert parsed.symbol == "AMD"
    assert parsed.trade_count == real_result.trade_count


def test_percentage_fields_are_converted_to_fractions(real_result):
    """Percent-to-fraction conversion, pinned against the config's units.

    This is the assertion that would have caught a straight passthrough.
    """
    parsed, _ = parse_core_backtest_result(real_result, symbol="AMD")
    assert parsed is not None

    # Tolerance is the module's documented 6-decimal rounding (matching the
    # pre-existing _parse_backtest_result convention), NOT slack on the
    # conversion itself: a percent-vs-fraction error is off by 100x and could
    # never hide inside 1e-6.
    assert parsed.total_return == pytest.approx(real_result.total_return_pct / 100.0, abs=1e-6)
    assert parsed.max_drawdown == pytest.approx(real_result.max_drawdown_pct / 100.0, abs=1e-6)
    assert parsed.win_rate == pytest.approx(real_result.win_rate_pct / 100.0, abs=1e-6)

    # A drawdown is a loss or nothing, and as a fraction it cannot exceed -1
    # unless the units are wrong. -20% must read as -0.20, never -20.0.
    assert -1.0 <= parsed.max_drawdown <= 0.0, (
        f"max_drawdown={parsed.max_drawdown} is outside the fraction range; "
        "the engine's percentage was passed through unconverted"
    )


def test_sharpe_is_computed_because_the_engine_does_not_report_it(real_result):
    """BacktestResult has no sharpe field; it must come from the equity curve.

    The old parser defaulted a missing sharpe to 0.0, which then failed the
    ``min_sharpe`` gate and rejected every candidate for the wrong reason.
    """
    assert not hasattr(real_result, "sharpe"), (
        "BacktestResult now reports sharpe directly; prefer the engine's value "
        "and delete the computation here rather than keeping two sources."
    )

    parsed, _ = parse_core_backtest_result(real_result, symbol="AMD")
    assert parsed is not None

    assert isinstance(parsed.sharpe, float)
    # Must be derived, not the 0.0 default the old code produced for any
    # unrecognised result.
    assert "missing_sharpe_defaulted" not in parsed.warnings
    assert "sharpe:computed_from_equity_curve" in parsed.warnings


def test_empty_equity_curve_yields_zero_sharpe_not_a_crash():
    """A no-trade result must parse, with an honest zero rather than an error."""
    empty = BackTestEngine().run(pd.DataFrame(), [])

    parsed, message = parse_core_backtest_result(empty, symbol="AMD")

    assert parsed is not None, f"a no-bars result should still parse: {message}"
    assert parsed.trade_count == 0
    assert parsed.sharpe == 0.0
    assert parsed.data_quality == "WARN", (
        "a result with no bars must not be reported as PASS quality"
    )