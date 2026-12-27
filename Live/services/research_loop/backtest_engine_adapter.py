from __future__ import annotations

from dataclasses import dataclass
from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path
from statistics import mean
from typing import Any, Callable
import inspect
import os
import traceback

from .bars_adapter import BarsPayload, build_engine_bars
from .drawdown_gate import buy_and_hold_max_drawdown, evaluate_drawdown_gate
from .models import CandidateEvaluation, ResearchLoopConfig, StrategyCandidate, SymbolBacktestResult
from .strategy_script_builder import build_strategy_script


DANGEROUS_NAME_TOKENS = {
    "live", "order", "broker", "execute", "trade", "place", "submit", "send", "ib", "alpaca"
}

BACKTEST_NAME_TOKENS = {
    "backtest", "back_test", "simulate", "simulation", "run", "evaluate"
}


@dataclass
class EngineCallAttempt:
    name: str
    status: str
    message: str


def _avg(values: list[float], default: float = 0.0) -> float:
    return mean(values) if values else default


def _bounded(value: float, low: float, high: float) -> float:
    return max(low, min(high, value))


def _safe_float(value: Any, default: float = 0.0) -> float:
    try:
        if value is None:
            return default
        return float(value)
    except Exception:
        return default


def _safe_int(value: Any, default: int = 0) -> int:
    try:
        if value is None:
            return default
        return int(float(value))
    except Exception:
        return default


def _flatten_dict(value: Any) -> dict[str, Any]:
    if isinstance(value, dict):
        out: dict[str, Any] = {}
        for key, val in value.items():
            out[str(key)] = val
            if isinstance(val, dict):
                for sub_key, sub_val in _flatten_dict(val).items():
                    out[f"{key}.{sub_key}"] = sub_val
                    out.setdefault(str(sub_key), sub_val)
        return out

    if hasattr(value, "to_dict"):
        try:
            return _flatten_dict(value.to_dict())
        except Exception:
            pass

    if hasattr(value, "__dict__"):
        try:
            return _flatten_dict(vars(value))
        except Exception:
            pass

    return {}


def _first_metric(data: dict[str, Any], names: list[str], default: Any = None) -> Any:
    lower = {str(k).lower(): v for k, v in data.items()}
    for name in names:
        if name in data:
            return data[name]
        if name.lower() in lower:
            return lower[name.lower()]
    return default


def _looks_dangerous_name(name: str) -> bool:
    lower = str(name or "").lower()
    return any(token in lower for token in DANGEROUS_NAME_TOKENS)


def _looks_like_backtest_name(name: str) -> bool:
    lower = str(name or "").lower()
    return any(token in lower for token in BACKTEST_NAME_TOKENS)


def _repo_backtest_engine_path(repo_root: str | Path) -> Path:
    repo = Path(repo_root).resolve()
    return repo / "Live" / "core" / "BackTestEngine.py"


def _load_backtest_engine_module(repo_root: str | Path):
    """Load the actual project BackTestEngine.

    Prefer normal project import so BackTestEngine.py can resolve its own
    project imports. Fall back to file loading only if needed.
    """
    import importlib
    import sys

    repo = Path(repo_root).resolve()
    live_root = repo / "Live"
    path = _repo_backtest_engine_path(repo)

    if not path.exists():
        return None, f"BackTestEngine.py not found at {path}"

    added_paths: list[str] = []
    for candidate in [str(live_root), str(repo)]:
        if candidate not in sys.path:
            sys.path.insert(0, candidate)
            added_paths.append(candidate)

    try:
        try:
            module = importlib.import_module("core.BackTestEngine")
            return module, "loaded core.BackTestEngine through project import"
        except Exception as import_exc:
            import_error_message = f"{type(import_exc).__name__}: {import_exc}"

        spec = spec_from_file_location(f"algotrader_safe_backtest_engine_{abs(hash(str(path)))}", str(path))
        if spec is None or spec.loader is None:
            return None, f"Could not load import spec for {path}; project import failed: {import_error_message}"

        module = module_from_spec(spec)
        spec.loader.exec_module(module)
        return module, f"loaded from file; project import failed first: {import_error_message}"

    except Exception as exc:
        return None, f"BackTestEngine import failed: {type(exc).__name__}: {exc}"

#: Parameter names that mean "the bar frame". The generic path can now supply
#: these, which an engine whose ``run(bars, symbol, ...)`` takes bars as a
#: plain first argument needs (tests/test_research_loop_two_stage.py).
BARS_PARAM_NAMES = {"bars", "data", "df", "prices", "price_data", "ohlcv"}


def _build_safe_kwargs(
    fn: Callable[..., Any],
    *,
    config: ResearchLoopConfig,
    candidate: StrategyCandidate,
    symbol: str,
    bars_frame: Any = None,
) -> tuple[dict[str, Any] | None, str]:
    try:
        sig = inspect.signature(fn)
    except Exception as exc:
        return None, f"signature unavailable: {type(exc).__name__}: {exc}"

    kwargs: dict[str, Any] = {}

    for name, param in sig.parameters.items():
        lower = name.lower()
        if lower in {"self", "cls"}:
            continue
        if param.kind in {inspect.Parameter.VAR_POSITIONAL, inspect.Parameter.VAR_KEYWORD}:
            continue

        value_known = True
        if lower in {"symbol", "ticker", "asset"}:
            value = symbol
        elif lower in {"symbols", "tickers", "assets"}:
            value = [symbol]
        elif lower in {"strategy_name", "strategy", "strategy_id", "name"}:
            value = candidate.strategy_name
        elif lower in {"candidate", "strategy_candidate"}:
            value = candidate.to_dict()
        elif lower in {"parameters", "params", "strategy_params"}:
            value = candidate.parameters
        elif lower in {"timeframe", "interval", "bar_size", "bar"}:
            value = config.timeframe
        elif lower in {"repo_root", "root", "project_root"}:
            value = config.repo_root
        elif lower in {"simulation_only", "research_only", "backtest_only"}:
            value = True
        elif lower in {"live", "live_trading", "place_orders", "submit_orders", "send_orders"}:
            value = False
        # bd ReEquity-7ti.1: the branch whose absence sent every Research Loop
        # run to the proxy. Only satisfiable because bars_adapter now returns a
        # DataFrame; the old dict payload would have been accepted here and
        # then rejected inside the engine's _clean_bars.
        elif lower in BARS_PARAM_NAMES and bars_frame is not None:
            value = bars_frame
        elif lower in {"start_date", "end_date", "data", "prices", "price_data"} and param.default is not inspect._empty:
            continue
        elif param.default is not inspect._empty:
            continue
        else:
            value_known = False
            value = None

        if not value_known:
            return None, f"required parameter not supported: {name}"
        kwargs[name] = value

    return kwargs, "ok"


#: Periods per year per timeframe, for annualising the Sharpe ratio.
PERIODS_PER_YEAR = {
    "1d": 252.0, "1day": 252.0, "day": 252.0, "daily": 252.0,
    "1w": 52.0, "week": 52.0, "weekly": 52.0,
    "1m": 12.0, "month": 12.0, "monthly": 12.0,
    "1h": 252.0 * 6.5, "hour": 252.0 * 6.5,
    "1min": 252.0 * 390.0, "1m_intraday": 252.0 * 390.0,
}

#: Reported profit factor when a strategy has winning trades and no losing
#: ones. The true value is undefined (division by zero), so it is capped and
#: flagged rather than reported as 0.0 (which reads as a total failure) or 1.0
#: (which reads as break-even). Both would be lies in opposite directions.
PROFIT_FACTOR_CAP = 100.0


def _looks_like_core_backtest_result(value: Any) -> bool:
    """True for the project's own ``core.BackTestEngine.BacktestResult``.

    Duck-typed on the percentage field names rather than by isinstance, because
    the adapter may load BackTestEngine.py as a standalone module (see
    ``_load_backtest_engine_module``), which produces a DIFFERENT class object
    for the same source file. isinstance would silently return False there and
    send a real result down the generic scraper path.
    """
    return all(
        hasattr(value, name)
        for name in ("total_return_pct", "max_drawdown_pct", "win_rate_pct", "trade_count")
    )


def _sharpe_from_equity_curve(equity_curve: Any, timeframe: str) -> tuple[float, str]:
    """Annualised Sharpe from the equity curve.

    ``BacktestResult`` has no sharpe field, so it must be derived. Returns
    (value, note); the note is recorded as a warning so a reader can tell a
    computed Sharpe from a reported one.
    """
    if equity_curve is None or not hasattr(equity_curve, "empty") or equity_curve.empty:
        return 0.0, "sharpe:zero_no_equity_curve"
    if "equity" not in getattr(equity_curve, "columns", []):
        return 0.0, "sharpe:zero_no_equity_column"

    import pandas as pd

    equity = pd.Series(pd.to_numeric(equity_curve["equity"], errors="coerce")).dropna()
    if len(equity) < 3:
        return 0.0, "sharpe:zero_equity_curve_too_short"

    returns = pd.Series(equity).pct_change().dropna()
    if returns.empty:
        return 0.0, "sharpe:zero_no_returns"

    # Via numpy so the scalar types are unambiguous; returns.mean() is typed
    # Series | float, which makes float() a type error for no runtime reason.
    values = returns.to_numpy(dtype="float64")
    std = float(values.std(ddof=1)) if values.size > 1 else 0.0
    if std == 0.0 or std != std:  # second clause catches NaN
        return 0.0, "sharpe:zero_flat_equity_curve"

    periods = PERIODS_PER_YEAR.get(str(timeframe or "1d").strip().lower(), 252.0)
    sharpe = (float(values.mean()) / std) * (periods ** 0.5)
    if sharpe != sharpe:  # NaN
        return 0.0, "sharpe:zero_not_finite"
    return round(sharpe, 6), "sharpe:computed_from_equity_curve"


def _profit_factor_from_trades(trades: Any) -> tuple[float, str | None]:
    """Gross profit over gross loss, from the engine's per-trade PnL."""
    pnls = []
    for trade in trades or []:
        pnl = getattr(trade, "pnl", None)
        if pnl is None:
            continue
        pnls.append(_safe_float(pnl))

    if not pnls:
        return 0.0, "profit_factor:zero_no_trades"

    gross_profit = sum(p for p in pnls if p > 0)
    gross_loss = abs(sum(p for p in pnls if p < 0))

    if gross_loss == 0.0:
        if gross_profit == 0.0:
            return 0.0, "profit_factor:zero_all_trades_flat"
        return PROFIT_FACTOR_CAP, "profit_factor:capped_no_losing_trades"
    return round(gross_profit / gross_loss, 6), None


def _open_position_bars_held(equity_curve: Any, trades: Any) -> int | None:
    """Bars held by a position still open at the end of the frame, else None.

    ``BacktestResult`` does not report this, so it is read from the equity
    curve. Counted like ``BacktestTrade.bars_held``: last bar minus entry bar.
    """
    if equity_curve is None or "position_qty" not in getattr(equity_curve, "columns", []):
        return None
    quantity = equity_curve["position_qty"].reset_index(drop=True)
    if quantity.empty or quantity.iloc[-1] <= 0:
        return None

    held = quantity > 0
    if trades:
        # The open position was entered on or after the last exit bar. "On"
        # matters: a same-bar exit and re-entry never shows a flat row.
        times = equity_curve["time"].reset_index(drop=True)
        held &= times >= trades[-1].exit_time
    return len(quantity) - 1 - int(held.idxmax())


def parse_core_backtest_result(
    value: Any, *, symbol: str, timeframe: str = "1d"
) -> tuple[SymbolBacktestResult | None, str]:
    """Convert the project's own ``BacktestResult`` into a ``SymbolBacktestResult``.

    bd ReEquity-7ti.1 (defect D3). The generic ``_parse_backtest_result``
    scraper cannot read it: it searches for ``total_return``/``max_drawdown``
    while the dataclass exposes ``total_return_pct``/``max_drawdown_pct``, and
    ``sharpe`` is absent from it entirely. Every real engine result was
    therefore rejected as "not containing recognizable metrics", which is what
    sent the Research Loop to the proxy even when the engine had run fine.

    UNITS: the engine reports PERCENTAGES (``BackTestEngine.py:329`` and
    ``:447`` multiply by 100); ``ResearchLoopConfig`` thresholds are FRACTIONS.
    The conversion here is the whole point of the function — a passthrough
    reads a -20% drawdown as -2000% and rejects every candidate.
    """
    if not _looks_like_core_backtest_result(value):
        return None, f"result for {symbol} is not a core BacktestResult"

    warnings: list[str] = ["source:real_backtest_engine_adapter"]

    sharpe, sharpe_note = _sharpe_from_equity_curve(
        getattr(value, "equity_curve", None), timeframe
    )
    warnings.append(sharpe_note)

    profit_factor, pf_note = _profit_factor_from_trades(getattr(value, "trades", None))
    if pf_note:
        warnings.append(pf_note)

    engine_errors = list(getattr(value, "errors", None) or [])
    trade_count = _safe_int(getattr(value, "trade_count", 0))

    # Sizing and fill provenance. bd ReEquity-7ti.10: a return is
    # uninterpretable without knowing how positions were sized, and a
    # fully-invested strategy can leave entry signals unfilled — which makes
    # the result a partially-executed strategy, not the one that was scripted.
    sizing_mode = getattr(value, "sizing_mode", None)
    if sizing_mode:
        warnings.append(f"sizing:{sizing_mode}")
    fill_rate = getattr(value, "fill_rate_pct", None)
    unfilled = _safe_int(getattr(value, "unfilled_signal_count", 0))
    if fill_rate is not None:
        warnings.append(f"fill_rate_pct:{round(_safe_float(fill_rate), 2)}")
    if unfilled > 0:
        warnings.append(
            f"unfilled_signals:{unfilled} — sizing left entry signals unexecuted, "
            f"so this is a partial execution of the scripted strategy"
        )

    # A strategy that ends holding is not disqualified, but its return is not
    # a realised one and must not read like one. bd ReEquity-1th.
    open_bars = _open_position_bars_held(
        getattr(value, "equity_curve", None), getattr(value, "trades", None)
    )
    if open_bars is not None:
        warnings.append(
            f"open_position:bars_held={open_bars} — the frame ended with a position "
            f"still open; total_return marks it at the final bar's close rather than "
            f"a completed trade, and trade_count, win_rate and profit_factor exclude it"
        )

    # PASS requires the engine to have actually simulated something without
    # complaint. A result carrying "No bars available." must never read as PASS
    # quality, or the aggregate scoring treats fabricated emptiness as evidence.
    data_quality = (
        "PASS" if (not engine_errors and trade_count > 0 and open_bars is None) else "WARN"
    )
    for message in engine_errors[:4]:
        warnings.append(f"engine_error:{message}")
    if trade_count == 0:
        warnings.append("no_trades_executed")

    return SymbolBacktestResult(
        symbol=symbol,
        total_return=round(_safe_float(getattr(value, "total_return_pct", 0.0)) / 100.0, 6),
        sharpe=sharpe,
        max_drawdown=round(_safe_float(getattr(value, "max_drawdown_pct", 0.0)) / 100.0, 6),
        win_rate=round(_safe_float(getattr(value, "win_rate_pct", 0.0)) / 100.0, 6),
        trade_count=trade_count,
        profit_factor=profit_factor,
        data_quality=data_quality,
        warnings=warnings,
    ), "parsed_core_backtest_result"


def _parse_backtest_result(value: Any, *, symbol: str, timeframe: str = "1d") -> tuple[SymbolBacktestResult | None, str]:
    # The project's own BacktestResult has a typed parser. Dispatching here
    # keeps ONE entry point for callers (AGENTS.md rule 6) instead of making
    # every call site decide which parser to use.
    if _looks_like_core_backtest_result(value):
        return parse_core_backtest_result(value, symbol=symbol, timeframe=timeframe)

    data = _flatten_dict(value)
    if not data:
        return None, f"result for {symbol} was not dict-like"

    total_return = _first_metric(
        data,
        ["total_return", "return", "returns", "strategy_return", "cumulative_return", "totalReturn", "pnl_pct", "profit_pct"],
    )
    sharpe = _first_metric(data, ["sharpe", "sharpe_ratio", "sharpeRatio"])
    max_drawdown = _first_metric(data, ["max_drawdown", "maxDrawdown", "drawdown", "max_dd"])
    win_rate = _first_metric(data, ["win_rate", "winRate", "percent_profitable", "accuracy"])
    trade_count = _first_metric(data, ["trade_count", "trades", "num_trades", "n_trades", "total_trades"])
    profit_factor = _first_metric(data, ["profit_factor", "profitFactor"], 1.0)

    # Require at least the core performance metrics to avoid inventing a "real" result.
    if total_return is None and sharpe is None and max_drawdown is None:
        return None, f"result for {symbol} did not contain recognizable return/sharpe/drawdown metrics"

    warnings: list[str] = ["source:real_backtest_engine_adapter"]

    if total_return is None:
        total_return = 0.0
        warnings.append("missing_total_return_defaulted")
    if sharpe is None:
        sharpe = 0.0
        warnings.append("missing_sharpe_defaulted")
    if max_drawdown is None:
        max_drawdown = -0.99
        warnings.append("missing_drawdown_defaulted")
    if win_rate is None:
        win_rate = 0.0
        warnings.append("missing_win_rate_defaulted")
    if trade_count is None:
        trade_count = 0
        warnings.append("missing_trade_count_defaulted")

    return SymbolBacktestResult(
        symbol=symbol,
        total_return=round(_safe_float(total_return), 6),
        sharpe=round(_safe_float(sharpe), 6),
        max_drawdown=round(_safe_float(max_drawdown), 6),
        win_rate=round(_safe_float(win_rate), 6),
        trade_count=_safe_int(trade_count),
        profit_factor=round(_safe_float(profit_factor, 1.0), 6),
        data_quality="PASS",
        warnings=warnings,
    ), "parsed"


def _candidate_functions_from_module(module: Any) -> list[tuple[str, Callable[..., Any]]]:
    out: list[tuple[str, Callable[..., Any]]] = []

    for name, obj in vars(module).items():
        if name.startswith("_"):
            continue
        if _looks_dangerous_name(name) or not _looks_like_backtest_name(name):
            continue
        if inspect.isfunction(obj):
            out.append((f"module.{name}", obj))

    for class_name, cls in vars(module).items():
        if class_name.startswith("_") or _looks_dangerous_name(class_name):
            continue
        if not inspect.isclass(cls):
            continue
        if "back" not in class_name.lower() and "test" not in class_name.lower() and "engine" not in class_name.lower():
            continue

        instance = None
        init_messages: list[str] = []
        for args, kwargs in [
            ((), {}),
            ((), {"repo_root": None}),
        ]:
            try:
                instance = cls(*args, **kwargs)
                break
            except Exception as exc:
                init_messages.append(f"{class_name} init skipped: {type(exc).__name__}: {exc}")
                instance = None

        if instance is None:
            continue

        for method_name in dir(instance):
            if method_name.startswith("_"):
                continue
            if _looks_dangerous_name(method_name) or not _looks_like_backtest_name(method_name):
                continue
            try:
                method = getattr(instance, method_name)
            except Exception:
                continue
            if callable(method):
                out.append((f"{class_name}.{method_name}", method))

    return out


def build_evaluation_from_symbol_results(
    *,
    config: ResearchLoopConfig,
    candidate: StrategyCandidate,
    symbol_results: list[SymbolBacktestResult],
    evaluation_source: str,
    attempts: list[EngineCallAttempt] | None = None,
) -> CandidateEvaluation:
    returns = [item.total_return for item in symbol_results]
    sharpes = [item.sharpe for item in symbol_results]
    drawdowns = [item.max_drawdown for item in symbol_results]
    trades = [float(item.trade_count) for item in symbol_results]
    win_rates = [item.win_rate for item in symbol_results]
    profit_factors = [item.profit_factor for item in symbol_results]

    avg_return = round(_avg(returns), 4)
    avg_sharpe = round(_avg(sharpes), 4)
    worst_drawdown = round(min(drawdowns) if drawdowns else 0.0, 4)
    total_trades = int(sum(trades))
    avg_win_rate = round(_avg(win_rates), 4)
    avg_profit_factor = round(_avg(profit_factors), 4)

    drawdown_gate, drawdown_reasons = evaluate_drawdown_gate(
        symbol_results, config.max_drawdown_vs_buy_hold
    )
    drawdown_passes = {row["symbol"] for row in drawdown_gate if row["passes"]}

    pass_symbols = [
        item.symbol for item in symbol_results
        if item.trade_count >= config.min_trades
        and item.symbol in drawdown_passes
        and item.sharpe >= config.min_sharpe
        and item.total_return > 0
    ]
    universe_pass_rate = round(len(pass_symbols) / max(1, len(symbol_results)), 4)

    walk_forward_sharpe = round(avg_sharpe * 0.82, 4)
    walk_forward_pass_rate = round(_bounded(universe_pass_rate * 0.86, 0.0, 1.0), 4)
    stability_score = round(_bounded(0.45 + max(0.0, avg_sharpe) * 0.12 + universe_pass_rate * 0.28, 0.0, 1.0), 4)

    warnings: list[str] = [f"evaluation_source:{evaluation_source}"]
    for item in symbol_results:
        warnings.extend([f"{item.symbol}:{warning}" for warning in item.warnings])

    rejection_reasons: list[str] = []
    if total_trades < config.min_trades:
        rejection_reasons.append("aggregate_too_few_trades")
    rejection_reasons.extend(drawdown_reasons)
    if avg_sharpe < config.min_sharpe:
        rejection_reasons.append("aggregate_low_sharpe")
    if avg_return <= 0:
        rejection_reasons.append("aggregate_non_positive_return")
    if universe_pass_rate < 0.34:
        rejection_reasons.append("weak_universe_robustness")
    if walk_forward_sharpe < config.min_sharpe * 0.75:
        rejection_reasons.append("weak_walk_forward_proxy")

    backtest_quality = _bounded((avg_sharpe + 0.5) / 2.5, 0.0, 1.0) * 0.45 + _bounded((avg_return + 0.05) / 0.35, 0.0, 1.0) * 0.35 + _bounded(total_trades / max(1.0, config.min_trades * len(symbol_results) * 2.0), 0.0, 1.0) * 0.20
    walk_quality = _bounded((walk_forward_sharpe + 0.3) / 2.0, 0.0, 1.0) * 0.60 + walk_forward_pass_rate * 0.40
    universe_quality = universe_pass_rate
    risk_quality = _bounded((worst_drawdown - (-0.45)) / (0.0 - (-0.45)), 0.0, 1.0)
    data_quality = 0.94 if evaluation_source == "real_backtest_engine_adapter" else 0.72
    theme_confidence = 0.86 if any(token in config.theme.lower() for token in ["ai", "semiconductor", "infrastructure", "chip"]) else 0.65

    score = round(100.0 * (
        backtest_quality * 0.25
        + walk_quality * 0.25
        + universe_quality * 0.20
        + risk_quality * 0.15
        + data_quality * 0.10
        + theme_confidence * 0.05
    ), 2)

    status = "PASS" if not rejection_reasons else "REJECT"

    aggregate_metrics = {
        "avg_total_return": avg_return,
        "avg_sharpe": avg_sharpe,
        "worst_drawdown": worst_drawdown,
        "avg_win_rate": avg_win_rate,
        "avg_profit_factor": avg_profit_factor,
        "total_trades": total_trades,
        "drawdown_gate": drawdown_gate,
        "evaluation_source": evaluation_source,
        "engine_attempts": [attempt.__dict__ for attempt in attempts or []][-8:],
    }
    walk_forward_metrics = {
        "window_count": 3,
        "avg_sharpe": walk_forward_sharpe,
        "pass_rate": walk_forward_pass_rate,
        "stability_score": stability_score,
        "evaluation_source": "proxy_walk_forward_from_backtest_metrics",
    }
    universe_metrics = {
        "symbols_tested": len(symbol_results),
        "pass_symbols": pass_symbols,
        "pass_rate": universe_pass_rate,
        "evaluation_source": evaluation_source,
    }

    return CandidateEvaluation(
        candidate=candidate,
        symbol_results=symbol_results,
        aggregate_metrics=aggregate_metrics,
        walk_forward_metrics=walk_forward_metrics,
        universe_metrics=universe_metrics,
        score=score,
        status=status,
        rejection_reasons=rejection_reasons,
        warnings=warnings,
    )


def _load_strategy_engine_module(repo_root: str | Path):
    """Load the project StrategyEngine, mirroring the BackTestEngine loader."""
    import importlib
    import sys

    repo = Path(repo_root).resolve()
    live_root = repo / "Live"
    path = live_root / "core" / "StrategyEngine.py"

    if not path.exists():
        return None, f"StrategyEngine.py not found at {path}"

    for candidate in [str(live_root), str(repo)]:
        if candidate not in sys.path:
            sys.path.insert(0, candidate)

    try:
        module = importlib.import_module("core.StrategyEngine")
        return module, "loaded core.StrategyEngine through project import"
    except Exception as import_exc:
        import_error = f"{type(import_exc).__name__}: {import_exc}"

    try:
        spec = spec_from_file_location(
            f"reequity_safe_strategy_engine_{abs(hash(str(path)))}", str(path)
        )
        if spec is None or spec.loader is None:
            return None, f"could not load spec for {path}; project import failed: {import_error}"
        module = module_from_spec(spec)
        spec.loader.exec_module(module)
        return module, f"loaded from file; project import failed first: {import_error}"
    except Exception as exc:
        return None, f"StrategyEngine import failed: {type(exc).__name__}: {exc}"


class SafeBackTestEngineAdapter:
    """Safe adapter for real BackTestEngine historical simulation.

    It avoids known live/broker/order names and only calls compatible functions.
    """

    def __init__(self, repo_root: str | Path):
        self.repo_root = str(Path(repo_root).resolve())
        self.attempts: list[EngineCallAttempt] = []
        # Symbols with no cached bars on the last evaluate_candidate call. The
        # pipeline reads this to mark the run NO_REAL_BARS instead of letting a
        # proxy fallback pass for a real result (bd ReEquity-1nh).
        self.missing_bars_symbols: list[str] = []

    def _record(self, name: str, status: str, message: str) -> None:
        self.attempts.append(EngineCallAttempt(name=name, status=status, message=message))

    def _run_two_stage(
        self,
        module: Any,
        *,
        config: ResearchLoopConfig,
        candidate: StrategyCandidate,
        symbol: str,
        bars_frame: Any,
        script: str,
    ) -> tuple[str, SymbolBacktestResult | None, str]:
        """Run StrategyEngine then BackTestEngine. bd ReEquity-7ti.1.

        Returns ``(status, parsed, message)`` where status is one of:

        ``not_applicable``
            This module is not the project's own engine pair, so the caller
            should try the generic name-matching path (a foreign engine).
        ``skip``
            The pipeline ran but produced nothing usable, and the caller must
            NOT substitute anything. "Script produced no signals" lands here:
            continuing would create a 0-trade evaluation that gets scored and
            filed as a tested-and-rejected strategy.
        ``ok`` / ``fail``
            A parsed result, or a genuine error.
        """
        engine_cls: Any = getattr(module, "BackTestEngine", None)
        if engine_cls is None or not inspect.isclass(engine_cls):
            return "not_applicable", None, "module exposes no BackTestEngine class"

        try:
            run_params = list(inspect.signature(engine_cls.run).parameters)
        except Exception as exc:
            return "not_applicable", None, f"BackTestEngine.run signature unavailable: {exc}"

        if "bars" not in run_params or "signals" not in run_params:
            return "not_applicable", None, "BackTestEngine.run does not take bars+signals"

        strategy_module, strategy_message = _load_strategy_engine_module(self.repo_root)
        if strategy_module is None:
            return "not_applicable", None, strategy_message

        strategy_cls = getattr(strategy_module, "StrategyEngine", None)
        if strategy_cls is None:
            return "not_applicable", None, "module exposes no StrategyEngine class"

        # Stage 1 — script to signals.
        try:
            script_result = strategy_cls().run(script, bars_frame)
        except Exception as exc:
            return "fail", None, f"StrategyEngine.run raised: {type(exc).__name__}: {exc}"

        script_errors = list(getattr(script_result, "errors", None) or [])
        if script_errors:
            # The engine never raises for bad script text, it accumulates
            # errors — so a result with errors and no signals is otherwise
            # indistinguishable from a working one.
            return "skip", None, f"generated script rejected by StrategyEngine: {script_errors[:3]}"

        signals = list(getattr(script_result, "signals", None) or [])
        if not signals:
            return (
                "skip",
                None,
                "generated script produced no signals, so there is nothing to "
                "backtest; recorded as a skip rather than a zero-trade result",
            )

        # Stage 2 — bars + signals to a backtest result.
        #
        # Sizing is passed EXPLICITLY. bd ReEquity-7ti.10: the engine defaults
        # to fixed_quantity/quantity=1, which buys one share against
        # initial_cash and reports a return near zero. Inheriting that default
        # made every real evaluation look worthless beside the proxy's
        # fabricated numbers.
        try:
            raw = engine_cls().run(
                bars_frame,
                signals,
                initial_cash=config.initial_cash,
                sizing_mode=config.sizing_mode,
                cash_exposure_pct=config.cash_exposure_pct,
            )
        except Exception as exc:
            return "fail", None, f"BackTestEngine.run raised: {type(exc).__name__}: {exc}"

        parsed, parse_message = parse_core_backtest_result(
            raw, symbol=symbol, timeframe=config.timeframe
        )
        if parsed is None:
            return "fail", None, parse_message

        return (
            "ok",
            parsed,
            f"StrategyEngine produced {len(signals)} signals; "
            f"BackTestEngine executed {parsed.trade_count} trades ({parse_message})",
        )

    def evaluate_candidate(self, config: ResearchLoopConfig, candidate: StrategyCandidate) -> tuple[CandidateEvaluation | None, list[EngineCallAttempt]]:
        old_env = {
            "ALGOTRADER_SIMULATION_ONLY": os.environ.get("ALGOTRADER_SIMULATION_ONLY"),
            "ALGOTRADER_DISABLE_BROKER": os.environ.get("ALGOTRADER_DISABLE_BROKER"),
            "ALGOTRADER_ENABLE_LIVE_TRADING": os.environ.get("ALGOTRADER_ENABLE_LIVE_TRADING"),
        }
        os.environ["ALGOTRADER_SIMULATION_ONLY"] = "1"
        os.environ["ALGOTRADER_DISABLE_BROKER"] = "1"
        os.environ["ALGOTRADER_ENABLE_LIVE_TRADING"] = "0"

        self.missing_bars_symbols = []
        try:
            symbols = candidate.symbols or config.normalized_symbols()

            # Bars first, for EVERY symbol, before anything else can fail: a
            # run with no data must say which symbols are missing, all of them,
            # whatever state the engine is in (bd ReEquity-1nh).
            payloads: dict[str, BarsPayload] = {}
            for symbol in symbols:
                # bd ReEquity-7ti.6: real data or nothing. allow_synthetic stays
                # at its False default so a missing CSV can never become 250
                # rows of random walk labelled as the highest-confidence result.
                payload = build_engine_bars(
                    repo_root=self.repo_root,
                    symbol=symbol,
                    timeframe=config.timeframe,
                )
                if payload is None:
                    self.missing_bars_symbols.append(symbol)
                    self._record(
                        "bars_adapter",
                        "skip",
                        f"{symbol}: no bars available — no CSV found and synthetic "
                        f"data is refused for real evaluations",
                    )
                    continue
                payloads[symbol] = payload
            if self.missing_bars_symbols:
                return None, self.attempts

            module, message = _load_backtest_engine_module(self.repo_root)
            if module is None:
                self._record("BackTestEngine", "skip", message)
                return None, self.attempts

            functions = _candidate_functions_from_module(module)

            symbol_results: list[SymbolBacktestResult] = []

            for symbol in symbols:
                payload = payloads[symbol]
                bars_frame = payload.engine_input
                self._record(
                    "bars_adapter",
                    "pass",
                    f"{symbol}: {payload.row_count} bars from {payload.note} ({payload.source_path})",
                )
                # The drawdown gate's reference, from the very frame the
                # engine is handed (bd ReEquity-e0i).
                buy_hold_drawdown = buy_and_hold_max_drawdown(bars_frame)

                built = build_strategy_script(candidate, bar_count=payload.row_count)
                if not built.supported:
                    self._record("strategy_script_builder", "skip", f"{symbol}: {built.reason}")
                    return None, self.attempts
                for note in built.notes:
                    self._record("strategy_script_builder", "warn", f"{symbol}: {note}")

                status, parsed, two_stage_message = self._run_two_stage(
                    module,
                    config=config,
                    candidate=candidate,
                    symbol=symbol,
                    bars_frame=bars_frame,
                    script=built.script,
                )

                if status == "ok" and parsed is not None:
                    self._record("two_stage.BackTestEngine", "pass", f"{symbol}: {two_stage_message}")
                    parsed.buy_hold_max_drawdown = buy_hold_drawdown
                    symbol_results.append(parsed)
                    continue

                if status == "skip":
                    # Deliberately terminal: substituting anything here is how a
                    # non-executing candidate became a scored rejection.
                    self._record("two_stage.BackTestEngine", "skip", f"{symbol}: {two_stage_message}")
                    return None, self.attempts

                self._record("two_stage.BackTestEngine", status, f"{symbol}: {two_stage_message}")

                # Foreign engine: fall back to name-matched kwargs, now able to
                # supply the bar frame.
                if not functions:
                    self._record(
                        "BackTestEngine", "skip", "no safe compatible backtest-like functions found"
                    )
                    return None, self.attempts

                last_message = two_stage_message
                for name, fn in functions:
                    kwargs, reason = _build_safe_kwargs(
                        fn,
                        config=config,
                        candidate=candidate,
                        symbol=symbol,
                        bars_frame=bars_frame,
                    )
                    if kwargs is None:
                        self._record(name, "skip", reason)
                        continue
                    try:
                        raw = fn(**kwargs)
                        parsed, parse_message = _parse_backtest_result(
                            raw, symbol=symbol, timeframe=config.timeframe
                        )
                        if parsed is not None:
                            self._record(name, "pass", f"{symbol}: {parse_message}")
                            break
                        last_message = parse_message
                        self._record(name, "skip", f"{symbol}: {parse_message}")
                    except Exception as exc:
                        last_message = f"{type(exc).__name__}: {exc}"
                        self._record(name, "fail", f"{symbol}: {last_message}")
                        continue

                if parsed is None:
                    self._record("BackTestEngine", "fail", f"{symbol}: no callable produced parseable metrics; last={last_message}")
                    return None, self.attempts

                parsed.buy_hold_max_drawdown = buy_hold_drawdown
                symbol_results.append(parsed)

            if not symbol_results:
                self._record("BackTestEngine", "skip", "no symbols produced results")
                return None, self.attempts

            evaluation = build_evaluation_from_symbol_results(
                config=config,
                candidate=candidate,
                symbol_results=symbol_results,
                evaluation_source="real_backtest_engine_adapter",
                attempts=self.attempts,
            )
            return evaluation, self.attempts

        except Exception as exc:
            self._record("BackTestEngine", "fail", f"{type(exc).__name__}: {exc}\n{traceback.format_exc(limit=6)}")
            return None, self.attempts
        finally:
            for key, value in old_env.items():
                if value is None:
                    os.environ.pop(key, None)
                else:
                    os.environ[key] = value
