from __future__ import annotations

from .backtest_engine_adapter import SafeBackTestEngineAdapter
from .models import CandidateEvaluation, ResearchLoopConfig, StrategyCandidate, SymbolBacktestResult
from .scoring import score_candidate


def _make_real_required_failure(config: ResearchLoopConfig, candidate: StrategyCandidate, message: str) -> CandidateEvaluation:
    symbols = candidate.symbols or config.normalized_symbols()
    symbol_results = [
        SymbolBacktestResult(
            symbol=symbol,
            total_return=0.0,
            sharpe=0.0,
            max_drawdown=-0.99,
            win_rate=0.0,
            trade_count=0,
            profit_factor=0.0,
            data_quality="WARN",
            warnings=["real_backtest_required_but_unavailable"],
        )
        for symbol in symbols
    ]
    return CandidateEvaluation(
        candidate=candidate,
        symbol_results=symbol_results,
        aggregate_metrics={
            "avg_total_return": 0.0,
            "avg_sharpe": 0.0,
            "worst_drawdown": -0.99,
            "avg_win_rate": 0.0,
            "avg_profit_factor": 0.0,
            "total_trades": 0,
            "evaluation_source": "real_required_failed",
        },
        walk_forward_metrics={
            "window_count": 0,
            "avg_sharpe": 0.0,
            "pass_rate": 0.0,
            "stability_score": 0.0,
            "evaluation_source": "not_run",
        },
        universe_metrics={
            "symbols_tested": len(symbol_results),
            "pass_symbols": [],
            "pass_rate": 0.0,
            "evaluation_source": "not_run",
        },
        score=0.0,
        status="REJECT",
        rejection_reasons=["real_backtest_engine_unavailable"],
        warnings=[message],
    )


def _mark_missing_bars(evaluation: CandidateEvaluation, missing: list[str]) -> None:
    """Record that the real path never ran because bars are missing.

    bd ReEquity-1nh. The orchestrator reads ``missing_bars_symbols`` to mark
    the whole run NO_REAL_BARS; without it a proxy fallback caused by absent
    data is indistinguishable from one caused by an inexpressible family.
    """
    if not missing:
        return
    evaluation.aggregate_metrics["missing_bars_symbols"] = list(missing)
    evaluation.warnings.append(f"no_real_bars:{','.join(missing)}")


def evaluate_candidate_for_loop(config: ResearchLoopConfig, candidate: StrategyCandidate) -> CandidateEvaluation:
    mode = str(getattr(config, "evaluation_mode", "hybrid_safe") or "hybrid_safe").strip().lower()

    if mode in {"proxy", "proxy_only", "simulation_proxy"}:
        evaluation = score_candidate(config, candidate)
        evaluation.aggregate_metrics["evaluation_source"] = "proxy"
        evaluation.walk_forward_metrics["evaluation_source"] = "proxy"
        evaluation.universe_metrics["evaluation_source"] = "proxy"
        evaluation.warnings.append("evaluation_source:proxy")
        return evaluation

    if mode in {"hybrid", "hybrid_safe", "real", "real_first", "real_required"}:
        adapter = SafeBackTestEngineAdapter(getattr(config, "repo_root", None) or ".")
        real_evaluation, attempts = adapter.evaluate_candidate(config, candidate)
        if real_evaluation is not None:
            return real_evaluation

        attempt_summary = "; ".join(f"{a.name}:{a.status}:{a.message}" for a in attempts[-5:]) or "no attempts"
        missing = list(adapter.missing_bars_symbols)
        if mode == "real_required":
            failure = _make_real_required_failure(config, candidate, f"real_backtest_engine_unavailable: {attempt_summary}")
            _mark_missing_bars(failure, missing)
            return failure

        fallback = score_candidate(config, candidate)
        fallback.aggregate_metrics["evaluation_source"] = "proxy_fallback_after_real_adapter"
        fallback.aggregate_metrics["real_adapter_attempts"] = [attempt.__dict__ for attempt in attempts][-8:]
        fallback.walk_forward_metrics["evaluation_source"] = "proxy_fallback"
        fallback.universe_metrics["evaluation_source"] = "proxy_fallback"
        fallback.warnings.append("evaluation_source:proxy_fallback_after_real_adapter")
        fallback.warnings.append(f"real_adapter_unavailable:{attempt_summary}")
        _mark_missing_bars(fallback, missing)
        return fallback

    fallback = score_candidate(config, candidate)
    fallback.aggregate_metrics["evaluation_source"] = f"proxy_unknown_mode_{mode}"
    fallback.warnings.append(f"unknown_evaluation_mode:{mode}")
    return fallback
