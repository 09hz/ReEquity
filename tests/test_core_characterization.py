"""Characterization tests for Live/core/ — the pure, Dash-free domain engines.

THESE ARE NOT CORRECTNESS TESTS. They lock in what the engines CURRENTLY do, so
that a refactor shows behaviour changes as an explicit diff instead of a silent
regression. A failure here means "behaviour changed" — then you decide whether
the change was intended.

core/ is the right place to start a suite for this repo: every module imports
standalone with no Dash dependency, and the engines are deterministic.
"""
from __future__ import annotations

import pandas as pd
import pytest

from core.BackTestEngine import BackTestEngine
from core.IndicatorEngine import IndicatorEngine
from core.StrategyEngine import StrategyEngine

pytestmark = pytest.mark.characterization

EMA_CROSSOVER_SCRIPT = """
fast = ta.ema(close, 9)
slow = ta.ema(close, 21)

plot fast
plot slow

buy when ta.crossover(fast, slow)
sell when ta.crossunder(fast, slow)
"""


def _summarize(series: pd.Series) -> dict:
    """Stable, version-tolerant summary of a float series."""
    clean = pd.to_numeric(series, errors="coerce").dropna()
    if clean.empty:
        return {"count": 0}
    return {
        "count": int(clean.count()),
        "first": round(float(clean.iloc[0]), 6),
        "last": round(float(clean.iloc[-1]), 6),
        "min": round(float(clean.min()), 6),
        "max": round(float(clean.max()), 6),
        "mean": round(float(clean.mean()), 6),
    }


class TestIndicatorEngine:
    def test_fixture_is_stable(self, bars):
        """Guard the INPUT. If this fails, every golden below is meaningless."""
        assert len(bars) == 120
        assert list(bars.columns) == [
            "time", "open", "high", "low", "close", "volume", "symbol",
        ]
        assert round(float(bars["close"].iloc[0]), 4) == 101.15
        assert round(float(bars["close"].iloc[-1]), 4) == 128.6318

    @pytest.mark.parametrize("length", [9, 21])
    def test_sma(self, bars, golden, length):
        out = IndicatorEngine().sma(bars, "close", length)
        golden(f"indicator_sma_{length}", _summarize(out))

    @pytest.mark.parametrize("length", [9, 21])
    def test_ema(self, bars, golden, length):
        out = IndicatorEngine().ema(bars, "close", length)
        golden(f"indicator_ema_{length}", _summarize(out))

    def test_rsi(self, bars, golden):
        out = IndicatorEngine().rsi(bars, "close", 14)
        golden("indicator_rsi_14", _summarize(out))

    def test_rsi_stays_in_bounds(self, bars):
        """A real invariant, not just a snapshot: RSI is a 0-100 oscillator."""
        out = pd.to_numeric(IndicatorEngine().rsi(bars, "close", 14), errors="coerce").dropna()
        assert not out.empty, "RSI produced no values on a 120-bar fixture"
        assert out.min() >= 0.0 and out.max() <= 100.0

    def test_highest_lowest(self, bars, golden):
        eng = IndicatorEngine()
        golden("indicator_highest_10", _summarize(eng.highest(bars, "high", 10)))
        golden("indicator_lowest_10", _summarize(eng.lowest(bars, "low", 10)))

    def test_highest_dominates_lowest(self, bars):
        """Invariant: rolling high is never below the rolling low."""
        eng = IndicatorEngine()
        hi = pd.to_numeric(eng.highest(bars, "high", 10), errors="coerce")
        lo = pd.to_numeric(eng.lowest(bars, "low", 10), errors="coerce")
        both = pd.concat([hi, lo], axis=1).dropna()
        assert (both.iloc[:, 0] >= both.iloc[:, 1]).all()


class TestStrategyEngine:
    def test_ema_crossover_script_parses_and_signals(self, bars):
        """The fixture is shaped to produce crossovers; assert it actually does.

        If this fails, the fixture stopped exercising the engine and the
        backtest goldens below degrade to 'no trades', which proves nothing.

        Sides are UPPERCASE ("BUY"/"SELL") — verified against the engine, not
        assumed. Anything comparing signal sides must match that casing.
        """
        result = StrategyEngine().run(EMA_CROSSOVER_SCRIPT, bars)
        assert result.errors == [], f"script failed to parse: {result.errors}"
        assert len(result.signals) > 0, "expected crossover signals on this fixture"
        assert {s.side for s in result.signals} <= {"BUY", "SELL"}

    def test_strategy_result_shape(self, bars, golden):
        result = StrategyEngine().run(EMA_CROSSOVER_SCRIPT, bars)
        golden("strategy_ema_crossover", {
            "signal_count": len(result.signals),
            "sides": sorted({s.side for s in result.signals}),
            "signal_indices": [s.index for s in result.signals],
            "plots": sorted(result.plots),
            "line_keys": sorted(result.lines.keys()),
            "order_intent_count": len(result.order_intents),
            "background_count": len(result.backgrounds),
            "errors": result.errors,
        })

    def test_empty_script_is_handled(self, bars):
        """Degenerate input must not raise."""
        result = StrategyEngine().run("", bars)
        assert result.signals == []


class TestBackTestEngine:
    def test_run_on_real_signals(self, bars, golden):
        """The full documented pipeline: StrategyEngine -> signals -> BackTestEngine.

        NOTE this two-stage shape. BackTestEngine.run(bars, signals, ...) requires
        BOTH, and signals come from StrategyEngine.run(script, bars). That is why
        the Research Loop's adapter cannot reach this engine by filling arguments
        by name alone (see bd ReEquity-7ti.1).
        """
        signals = StrategyEngine().run(EMA_CROSSOVER_SCRIPT, bars).signals
        result = BackTestEngine().run(
            bars,
            signals,
            initial_cash=100_000.0,
            quantity=10,
            execution_mode="next_open",
            commission_per_order=0.0,
            slippage_bps=1.0,
        )
        golden("backtest_ema_crossover", {
            "trade_count": len(result.trades),
            "errors": result.errors,
            "warnings": result.warnings,
            **{
                k: (round(float(v), 6) if isinstance(v, (int, float)) else v)
                for k, v in vars(result).items()
                if k not in {"trades", "equity_curve", "errors", "warnings"}
                and not callable(v)
            },
        })

    def test_missing_ohlc_column_raises(self, bars):
        """_clean_bars requires open/high/low/close and RAISES ValueError.

        Verified against the engine: it does NOT catch this into result.errors
        the way it catches other failures. Callers must handle the exception.
        This asymmetry is the documented contract, not a bug to fix here.
        """
        broken = bars.drop(columns=["high"])
        signals = StrategyEngine().run(EMA_CROSSOVER_SCRIPT, bars).signals
        with pytest.raises(ValueError, match="missing column: high"):
            BackTestEngine().run(broken, signals)

    def test_no_signals_produces_no_trades(self, bars):
        result = BackTestEngine().run(bars, [], initial_cash=100_000.0)
        assert len(result.trades) == 0
