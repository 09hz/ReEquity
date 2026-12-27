"""The Theme run drawdown gate: relative to each symbol's buy-and-hold.

bd ReEquity-e0i, owner decision 2026-12-27; carried into Auto Lab's Theme run
mode by bd ReEquity-3d0.7. A symbol passes when the
strategy's max drawdown is no worse than ``ratio`` (default 0.75) times THAT
symbol's own buy-and-hold max drawdown over the same bars the strategy was
evaluated on. Buy-and-hold -0.60 gives a limit of -0.45: a strategy at -0.40
passes, one at -0.50 fails.

This replaced a fixed ``max_drawdown_limit=-0.20`` compared against the worst
symbol, which rejected every long-only family whenever the universe held a
single high-beta name. The Theme run also hands each symbol's limit to Auto
Lab's scorecard as ``ExperimentGoal.max_drawdown_pct``, so no absolute
drawdown cap sneaks back in through the scorer.

Floor: when buy-and-hold barely drew down (a monotonic rise gives 0.0) the
ratio would demand a strategy with no drawdown at all, which no strategy that
ever holds a position can meet. The limit is therefore never tighter than
``DRAWDOWN_LIMIT_FLOOR`` (-5%).
"""

from __future__ import annotations

from typing import Any, Iterable

from .theme_models import ThemeSymbolResult

#: The tightest limit the gate will ever impose, as a fraction.
DRAWDOWN_LIMIT_FLOOR = -0.05

BREACH_WARNING = "relative_drawdown_limit_breach"
MISSING_REFERENCE_WARNING = "drawdown_reference_missing"


def buy_and_hold_max_drawdown(bars: Any) -> float:
    """Max drawdown of holding the close series, as a fraction (<= 0).

    Accepts the engine's bar frame and drops rows the way
    ``BackTestEngine._clean_bars`` does (non-numeric OHLC, unparseable
    ``time``), so the reference is measured on the bars the strategy actually
    ran on rather than on the raw input.
    """
    import pandas as pd

    frame = bars if isinstance(bars, pd.DataFrame) else pd.DataFrame({"close": list(bars)})
    if "close" not in frame.columns:
        raise ValueError("bars have no close column; buy-and-hold drawdown is undefined")

    clean = frame.copy()
    subset = [col for col in ("open", "high", "low", "close") if col in clean.columns]
    for col in subset:
        clean[col] = pd.to_numeric(clean[col], errors="coerce")
    if "time" in clean.columns:
        clean["time"] = pd.to_datetime(clean["time"], errors="coerce", format="mixed")
        subset.append("time")
    clean = clean.dropna(subset=subset)

    close = clean["close"].astype("float64")
    close = close[close > 0]
    if len(close) < 2:
        return 0.0
    drawdown = close / close.cummax() - 1.0
    return round(float(drawdown.min()), 6)


def relative_drawdown_limit(buy_hold_max_drawdown: float, ratio: float) -> float:
    """``ratio`` x buy-and-hold drawdown, never tighter than the floor."""
    if ratio <= 0:
        raise ValueError(f"max_drawdown_vs_buy_hold must be positive, got {ratio}")
    return round(min(ratio * float(buy_hold_max_drawdown), DRAWDOWN_LIMIT_FLOOR), 6)


def apply_drawdown_gate(result: ThemeSymbolResult, ratio: float) -> bool:
    """Set ``result.drawdown_limit`` and return True when the symbol passes.

    A result with no buy-and-hold reference fails: there is nothing to be
    relative to, and waving it through would reinstate a gate of "no limit".
    The matching warning is added once, so the call is idempotent.
    """
    if result.buy_hold_max_drawdown is None:
        result.drawdown_limit = None
        _add_warning(result, MISSING_REFERENCE_WARNING)
        return False

    result.drawdown_limit = relative_drawdown_limit(result.buy_hold_max_drawdown, ratio)
    passes = result.max_drawdown >= result.drawdown_limit
    if not passes:
        _add_warning(result, BREACH_WARNING)
    return passes


def evaluate_drawdown_gate(
    symbol_results: Iterable[ThemeSymbolResult], ratio: float
) -> tuple[list[dict[str, Any]], list[str]]:
    """Apply the gate to every symbol.

    Returns ``(table, rejection_reasons)``. The table has one row per symbol
    (strategy DD, buy-and-hold DD, limit, verdict) so a reader can see why a
    candidate passed or failed. The aggregate rejects when ANY symbol breaches
    its own limit.
    """
    table: list[dict[str, Any]] = []
    reasons: list[str] = []
    for item in symbol_results:
        passes = apply_drawdown_gate(item, ratio)
        table.append(
            {
                "symbol": item.symbol,
                "strategy_max_drawdown": item.max_drawdown,
                "buy_hold_max_drawdown": item.buy_hold_max_drawdown,
                "drawdown_limit": item.drawdown_limit,
                "passes": passes,
            }
        )
        if not passes:
            reason = (
                MISSING_REFERENCE_WARNING if item.buy_hold_max_drawdown is None else BREACH_WARNING
            )
            if reason not in reasons:
                reasons.append(reason)
    return table, reasons


def _add_warning(result: ThemeSymbolResult, warning: str) -> None:
    if warning not in result.warnings:
        result.warnings.append(warning)
