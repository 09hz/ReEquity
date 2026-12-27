"""Evaluate one Theme-mode candidate on Auto Lab's real engine path.

bd ReEquity-3d0.7. For each symbol the candidate's family becomes a script
(``theme_scripts``), is sized by Auto Lab's ``sizing`` module, run through
Auto Lab's ``CoreStrategyBacktestAdapter`` (StrategyEngine then
BackTestEngine), scored by Auto Lab's ``scorecard`` against the symbol's
relative drawdown limit, and re-run fixed across Auto Lab's rolling windows
(``walk_forward_runner.run_rolling_stress_test``).

What the Research Loop had and this module deliberately does NOT have:

* a hash-proxy scorer to fall back on. A candidate the engine did not run is
  ``NOT_BACKTESTABLE`` (family inexpressible) or ``UNTESTED`` (engine error,
  zero signals, no bars) and carries no score at all (bd ReEquity-ygs);
* its own engine adapter, bars loader and result scraper. Auto Lab's are the
  canonical ones (AGENTS.md rule 6);
* a walk-forward figure derived from Sharpe. The rolling windows here are real
  engine runs; they are reported and persisted but are not a gate.
"""

from __future__ import annotations

import dataclasses
from statistics import mean
from typing import Any

from .adapters import CoreStrategyBacktestAdapter
from .drawdown_gate import (
    buy_and_hold_max_drawdown,
    evaluate_drawdown_gate,
    relative_drawdown_limit,
)
from .models import (
    ExperimentGoal,
    NormalizedBacktestResult,
    StrategyCandidate,
    safe_float,
    safe_int,
)
from .scorecard import score_strategy_result
from .sizing import SizingConfig, apply_simulation_sizing_to_candidate, first_close_price
from .theme_models import (
    MIN_UNIVERSE_PASS_RATE,
    NOT_BACKTESTABLE_STATUS,
    NOT_BACKTESTED_SOURCE,
    REAL_ENGINE_SOURCE,
    UNTESTED_STATUS,
    ThemeEvaluation,
    ThemeRunConfig,
    ThemeSymbolResult,
)
from .theme_scripts import build_strategy_script
from .walk_forward_runner import run_rolling_stress_test

NOT_EXPRESSIBLE_REASON = "family not expressible as a single-symbol script; not backtested"
NO_SIGNALS_REASON = (
    "generated script produced no signals, so there was nothing to backtest; "
    "recorded as untested rather than as a zero-trade result"
)

#: Periods per year per timeframe, for annualising the Sharpe ratio.
PERIODS_PER_YEAR = {
    "1d": 252.0,
    "1day": 252.0,
    "day": 252.0,
    "daily": 252.0,
    "1w": 52.0,
    "week": 52.0,
    "weekly": 52.0,
    "1h": 252.0 * 6.5,
    "hour": 252.0 * 6.5,
}

#: Fewest bars a rolling window may hold.
ROLLING_MIN_BARS = 20


def _avg(values: list[float]) -> float:
    return mean(values) if values else 0.0


def sharpe_from_equity_curve(
    equity_curve: list[dict[str, Any]], timeframe: str
) -> tuple[float, str]:
    """Annualised Sharpe from the engine's equity curve, with a provenance note.

    BackTestEngine reports no Sharpe, so it is derived here; the note says
    whether it was computed or zeroed and why.
    """
    equity = [safe_float(row.get("equity"), float("nan")) for row in equity_curve or []]
    equity = [value for value in equity if value == value]
    if len(equity) < 3:
        return 0.0, "sharpe:zero_equity_curve_too_short"
    returns = [
        current / previous - 1.0
        for previous, current in zip(equity[:-1], equity[1:], strict=True)
        if previous
    ]
    if len(returns) < 2:
        return 0.0, "sharpe:zero_no_returns"
    average = mean(returns)
    variance = sum((value - average) ** 2 for value in returns) / (len(returns) - 1)
    std = variance**0.5
    if std == 0.0:
        return 0.0, "sharpe:zero_flat_equity_curve"
    periods = PERIODS_PER_YEAR.get(str(timeframe or "1d").strip().lower(), 252.0)
    return round(average / std * periods**0.5, 6), "sharpe:computed_from_equity_curve"


def open_position_bars_held(
    equity_curve: list[dict[str, Any]], trades: list[dict[str, Any]]
) -> int | None:
    """Bars held by a position still open at the end of the frame, else None.

    Counted like ``BacktestTrade.bars_held``: last bar minus entry bar. The open
    position was entered on or after the last exit bar; "on" matters because a
    same-bar exit and re-entry never shows a flat row (bd ReEquity-1th).
    """
    rows = list(equity_curve or [])
    if not rows or safe_int(rows[-1].get("position_qty"), 0) <= 0:
        return None
    first_allowed = 0
    if trades:
        last_exit = trades[-1].get("exit_time")
        for index, row in enumerate(rows):
            if row.get("time") == last_exit:
                first_allowed = index
                break
    for index in range(first_allowed, len(rows)):
        if safe_int(rows[index].get("position_qty"), 0) > 0:
            return len(rows) - 1 - index
    return None


def symbol_result_from_engine(
    result: NormalizedBacktestResult, *, symbol: str, timeframe: str = "1d"
) -> ThemeSymbolResult:
    """Auto Lab's normalized engine result as a ThemeSymbolResult in FRACTIONS.

    UNITS: the engine and Auto Lab's metrics are PERCENTAGES
    (``max_drawdown_pct`` is stored as a positive magnitude). The drawdown gate
    compares fractions, so -20% must read as -0.20, never -20.0 (bd
    ReEquity-7ti.1); a passthrough would reject every candidate.
    """
    metrics = dict(result.metrics or {})
    warnings: list[str] = [f"source:{REAL_ENGINE_SOURCE}"]

    sharpe, sharpe_note = sharpe_from_equity_curve(result.equity_curve, timeframe)
    warnings.append(sharpe_note)

    trade_count = safe_int(metrics.get("trade_count"), 0)
    sizing_mode = metrics.get("sizing_mode")
    if sizing_mode:
        warnings.append(f"sizing:{sizing_mode}")
    if "fill_rate_pct" in metrics:
        warnings.append(f"fill_rate_pct:{round(safe_float(metrics.get('fill_rate_pct')), 2)}")
    unfilled = safe_int(metrics.get("unfilled_signal_count"), 0)
    if unfilled > 0:
        warnings.append(
            f"unfilled_signals:{unfilled} — sizing left entry signals unexecuted, "
            f"so this is a partial execution of the scripted strategy"
        )

    # A strategy that ends holding is not disqualified, but its return is not
    # a realised one and must not read like one. bd ReEquity-1th.
    open_bars = open_position_bars_held(result.equity_curve, result.trades)
    if open_bars is not None:
        warnings.append(
            f"open_position:bars_held={open_bars} — the frame ended with a position "
            f"still open; total_return marks it at the final bar's close rather than "
            f"a completed trade, and trade_count, win_rate and profit_factor exclude it"
        )

    engine_errors = list(result.errors or [])
    for message in engine_errors[:4]:
        warnings.append(f"engine_error:{message}")
    if trade_count == 0:
        warnings.append("no_trades_executed")
    data_quality = (
        "PASS" if (not engine_errors and trade_count > 0 and open_bars is None) else "WARN"
    )

    return ThemeSymbolResult(
        symbol=symbol,
        total_return=round(safe_float(metrics.get("total_return_pct")) / 100.0, 6),
        sharpe=sharpe,
        max_drawdown=round(-abs(safe_float(metrics.get("max_drawdown_pct"))) / 100.0, 6),
        win_rate=round(safe_float(metrics.get("win_rate_pct")) / 100.0, 6),
        trade_count=trade_count,
        profit_factor=round(safe_float(metrics.get("profit_factor")), 6),
        data_quality=data_quality,
        warnings=warnings,
    )


def not_evaluated(
    candidate: StrategyCandidate,
    *,
    status: str,
    reasons: list[str],
    warnings: list[str] | None = None,
    extra: dict[str, Any] | None = None,
) -> ThemeEvaluation:
    """A candidate the engine never ran: honest status, no numbers, no score."""
    aggregate: dict[str, Any] = {"evaluation_source": NOT_BACKTESTED_SOURCE}
    aggregate.update(extra or {})
    return ThemeEvaluation(
        candidate=candidate,
        symbol_results=[],
        aggregate_metrics=aggregate,
        walk_forward_metrics={},
        universe_metrics={},
        score=None,
        status=status,
        rejection_reasons=list(reasons),
        warnings=list(warnings or []),
    )


def _walk_forward_metrics(symbol_results: list[ThemeSymbolResult]) -> dict[str, Any]:
    rolled = [item.rolling for item in symbol_results if item.rolling]
    if not rolled:
        return {}
    return {
        "window_count": max(safe_int(item.get("rolling_window_count"), 0) for item in rolled),
        "avg_sharpe": None,
        "pass_rate": round(
            _avg([safe_float(item.get("rolling_pass_rate_pct")) for item in rolled]) / 100.0, 4
        ),
        "stability_score": round(
            _avg([safe_float(item.get("rolling_median_score")) for item in rolled]) / 100.0, 4
        ),
        "max_drawdown": round(
            -max(abs(safe_float(item.get("rolling_worst_drawdown_pct"))) for item in rolled)
            / 100.0,
            6,
        ),
        "status_by_symbol": {
            item.symbol: item.rolling.get("rolling_status")
            for item in symbol_results
            if item.rolling
        },
        "evaluation_source": REAL_ENGINE_SOURCE,
        "method": "auto_lab_rolling_windows_fixed_candidate",
    }


def decide_theme_candidate(
    config: ThemeRunConfig,
    candidate: StrategyCandidate,
    symbol_results: list[ThemeSymbolResult],
) -> ThemeEvaluation:
    """The candidate's verdict from its per-symbol engine results.

    REJECT when ANY symbol breaches its own relative drawdown limit (owner
    rule, bd ReEquity-e0i), when fewer than ``MIN_UNIVERSE_PASS_RATE`` of the
    symbols pass (a symbol passes on Auto Lab's scorecard ``research_pass``
    AND the drawdown gate), when the aggregate trade count is below
    ``min_trades``, or when the average return is not positive. The score is
    the mean of Auto Lab's scorecard totals.
    """
    drawdown_gate, drawdown_reasons = evaluate_drawdown_gate(
        symbol_results, config.max_drawdown_vs_buy_hold
    )
    drawdown_passes = {row["symbol"] for row in drawdown_gate if row["passes"]}
    pass_symbols = [
        item.symbol
        for item in symbol_results
        if item.research_pass and item.symbol in drawdown_passes
    ]
    pass_rate = round(len(pass_symbols) / max(1, len(symbol_results)), 4)

    total_trades = int(sum(item.trade_count for item in symbol_results))
    avg_return = round(_avg([item.total_return for item in symbol_results]), 4)

    rejection_reasons: list[str] = []
    if total_trades < config.min_trades:
        rejection_reasons.append("aggregate_too_few_trades")
    rejection_reasons.extend(drawdown_reasons)
    if avg_return <= 0:
        rejection_reasons.append("aggregate_non_positive_return")
    if pass_rate < MIN_UNIVERSE_PASS_RATE:
        rejection_reasons.append("weak_universe_robustness")

    warnings = [f"evaluation_source:{REAL_ENGINE_SOURCE}"]
    for item in symbol_results:
        warnings.extend(f"{item.symbol}:{warning}" for warning in item.warnings)

    return ThemeEvaluation(
        candidate=candidate,
        symbol_results=symbol_results,
        aggregate_metrics={
            "avg_total_return": avg_return,
            "avg_sharpe": round(_avg([item.sharpe for item in symbol_results]), 4),
            "worst_drawdown": round(
                min((item.max_drawdown for item in symbol_results), default=0.0), 4
            ),
            "avg_win_rate": round(_avg([item.win_rate for item in symbol_results]), 4),
            "avg_profit_factor": round(_avg([item.profit_factor for item in symbol_results]), 4),
            "total_trades": total_trades,
            "drawdown_gate": drawdown_gate,
            "evaluation_source": REAL_ENGINE_SOURCE,
        },
        walk_forward_metrics=_walk_forward_metrics(symbol_results),
        universe_metrics={
            "symbols_tested": len(symbol_results),
            "pass_symbols": pass_symbols,
            "pass_rate": pass_rate,
            "evaluation_source": REAL_ENGINE_SOURCE,
        },
        score=round(_avg([item.score for item in symbol_results]), 2),
        status="PASS" if not rejection_reasons else "REJECT",
        rejection_reasons=rejection_reasons,
        warnings=warnings,
    )


def _compact_rolling(summary: dict[str, Any]) -> dict[str, Any]:
    return {key: value for key, value in summary.items() if key != "rolling_windows"}


def evaluate_theme_candidate(
    config: ThemeRunConfig,
    candidate: StrategyCandidate,
    bars_by_symbol: dict[str, Any],
    *,
    adapter: Any | None = None,
) -> ThemeEvaluation:
    """Backtest ``candidate`` on every symbol and return its verdict.

    Any symbol the engine cannot genuinely run ends the candidate as
    NOT_BACKTESTABLE or UNTESTED; substituting anything there is how a
    non-executing candidate used to become a scored rejection.
    """
    adapter = adapter or CoreStrategyBacktestAdapter()
    sizing = SizingConfig(
        sizing_mode=config.sizing_mode,
        cash_exposure_pct=config.cash_exposure_pct,
        fixed_quantity=config.fixed_quantity,
    )
    scripts: dict[str, str] = {}
    symbol_results: list[ThemeSymbolResult] = []

    for symbol in candidate.symbols or config.normalized_symbols():
        bars = bars_by_symbol[symbol]
        built = build_strategy_script(candidate, bar_count=len(bars))
        if not built.supported:
            return not_evaluated(
                candidate,
                status=NOT_BACKTESTABLE_STATUS,
                reasons=[NOT_EXPRESSIBLE_REASON],
                warnings=[f"script_builder:{built.reason}"],
                extra={"ignored_parameters": built.ignored_parameters},
            )
        scripts[symbol] = built.script

        sized = apply_simulation_sizing_to_candidate(
            dataclasses.replace(candidate, script=built.script, symbols=[symbol]),
            initial_cash=config.initial_cash,
            reference_price=first_close_price(bars),
            config=sizing,
        )
        # The drawdown gate's reference, from the very bars the engine is
        # handed (bd ReEquity-e0i). The same limit is the scorecard's drawdown
        # cap, so the scorer applies the owner's rule rather than a fixed 30%.
        buy_hold = buy_and_hold_max_drawdown(bars)
        limit = relative_drawdown_limit(buy_hold, config.max_drawdown_vs_buy_hold)
        goal = ExperimentGoal(
            question=f"Theme run '{config.theme}': {candidate.name} on {symbol}.",
            symbols=[symbol],
            timeframe=config.timeframe,
            starting_cash=config.initial_cash,
            target_equity=config.target_cash,
            max_drawdown_pct=abs(limit) * 100.0,
            min_trades=1,
            simulation_only=True,
            notes="Theme run backtest; simulation-only.",
        )
        result = adapter.run_candidate(candidate=sized, bars=bars, goal=goal, symbol=symbol)
        if not result.ok:
            return not_evaluated(
                candidate,
                status=UNTESTED_STATUS,
                reasons=[f"engine did not run on {symbol}: {'; '.join(result.errors[:3])}"],
            )
        if safe_int(result.raw_summary.get("signal_count"), 0) == 0:
            return not_evaluated(
                candidate,
                status=UNTESTED_STATUS,
                reasons=[f"{NO_SIGNALS_REASON} ({symbol})"],
            )

        scorecard = score_strategy_result(result, goal)
        symbol_result = symbol_result_from_engine(result, symbol=symbol, timeframe=config.timeframe)
        symbol_result.buy_hold_max_drawdown = buy_hold
        symbol_result.score = scorecard.total_score
        symbol_result.grade = scorecard.grade
        symbol_result.research_pass = scorecard.research_pass
        symbol_result.fail_reasons = list(scorecard.fail_reasons)
        symbol_result.warnings.extend(f"script:{note}" for note in built.notes)
        if config.rolling_windows > 0:
            symbol_result.rolling = _compact_rolling(
                run_rolling_stress_test(
                    adapter=adapter,
                    candidate=sized,
                    symbol=symbol,
                    test_bars=bars,
                    timeframe=config.timeframe,
                    initial_cash=config.initial_cash,
                    target_equity=config.target_cash,
                    max_drawdown_pct=goal.max_drawdown_pct,
                    window_count=config.rolling_windows,
                    min_bars=ROLLING_MIN_BARS,
                    commission_per_order=goal.commission_per_order,
                    slippage_bps=goal.slippage_bps,
                )
            )
        symbol_results.append(symbol_result)

    evaluation = decide_theme_candidate(config, candidate, symbol_results)
    evaluation.aggregate_metrics["scripts"] = scripts
    return evaluation
