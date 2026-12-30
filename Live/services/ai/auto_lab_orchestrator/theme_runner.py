"""Auto Lab's Theme run mode: entry point (bd ReEquity-3d0.7).

``run_theme(config)`` is what the Auto Lab tab's "Run Theme" button calls and
what a headless caller uses. It replaced the Research Loop orchestrator
(owner decision 2026-12-27, option b: fold), which ran the same job on its own
adapter, bars loader and proxy scorer beside Auto Lab.

Order of work:

1. generate the theme candidates;
2. load every symbol's cached bars through Auto Lab's runner loader with
   ``local_only`` - a Theme run never downloads. Any symbol without usable
   bars blocks the run (NO_REAL_BARS, every candidate UNTESTED, nothing
   backtested; bd ReEquity-1nh);
3. evaluate each candidate on the real engine (``theme_evaluation``);
4. survivors are the PASS candidates; write the report, persist to the quant
   schema, write memory feedback.
"""

from __future__ import annotations

import argparse
from pathlib import Path
from typing import Any

from .models import utc_now_iso
from .theme_candidates import generate_theme_candidates
from .theme_evaluation import evaluate_theme_candidate, not_evaluated
from .theme_models import (
    NO_REAL_BARS_STATUS,
    REAL_ENGINE_SOURCE,
    UNTESTED_STATUS,
    ThemeEvaluation,
    ThemeRunConfig,
    ThemeRunResult,
    make_theme_run_id,
)
from .theme_persistence import persist_theme_run
from .theme_reports import no_real_bars_message, write_theme_feedback, write_theme_reports


def default_live_root() -> Path:
    return Path(__file__).resolve().parents[3]


def load_theme_bars(
    live_root: Path, symbols: list[str], timeframe: str
) -> tuple[dict[str, Any], dict[str, str]]:
    """Cached bars per symbol via Auto Lab's loader, local only.

    Returns ``(bars_by_symbol, missing)`` where ``missing`` maps each symbol
    without usable bars to the reason. ``local_only`` means
    ``bootstrap_bars_csv`` never reaches IBKR or yfinance, and its coverage and
    quality checks apply exactly as they do for a Universe run.
    """
    from .data_adapters import load_csv_bars
    from .runner_bars import load_runner_bars

    args = argparse.Namespace(local_only=True, yfinance_first=False, timeframe=timeframe)
    bars_by_symbol: dict[str, Any] = {}
    missing: dict[str, str] = {}
    for symbol in symbols:
        try:
            boot = load_runner_bars(live_root=live_root, symbol=symbol, start="", end="", args=args)
            bars, _profile = load_csv_bars(csv_path=boot.csv_path, symbol=symbol)
        except Exception as exc:
            missing[symbol] = f"{type(exc).__name__}: {exc}"
            continue
        bars_by_symbol[symbol] = bars
    return bars_by_symbol, missing


def evaluation_basis(evaluations: list[ThemeEvaluation]) -> str:
    """real / mixed / none, from each candidate's evaluation_source."""
    real = sum(1 for item in evaluations if item.evaluation_source == REAL_ENGINE_SOURCE)
    if not evaluations or real == 0:
        return "none"
    return "real" if real == len(evaluations) else "mixed"


def run_theme(config: ThemeRunConfig) -> ThemeRunResult:
    started_at = utc_now_iso()
    live_root = Path(config.live_root).resolve() if config.live_root else default_live_root()
    config.live_root = str(live_root)
    symbols = config.normalized_symbols()
    if not symbols:
        # bd ReEquity-2e8: a run with nothing to test fails here, before any
        # row is written. It used to record whatever the symbols input split
        # into - the catalog has Theme runs whose only symbol is "]".
        raise ValueError(
            "Theme run needs at least one symbol: "
            f"{config.symbols!r} resolved to no ticker. Enter symbols such as "
            "AMD,NVDA (letters, digits, dot or dash; 10 characters at most)."
        )
    run_id = make_theme_run_id()
    errors: list[str] = []

    candidates = generate_theme_candidates(
        theme=config.theme,
        symbols=symbols,
        max_candidates=config.max_candidates,
        seed=config.seed,
    )
    bars_by_symbol, missing_reasons = load_theme_bars(live_root, symbols, config.timeframe)
    missing = [symbol for symbol in symbols if symbol in missing_reasons]

    if missing:
        # bd ReEquity-1nh: blocked, says which symbols, promotes nothing, and
        # backtests nothing - there is no proxy to stand in.
        message = no_real_bars_message(missing)
        errors.append(message)
        errors.extend(f"{symbol}: {missing_reasons[symbol]}" for symbol in missing)
        evaluations = [
            not_evaluated(
                candidate,
                status=UNTESTED_STATUS,
                reasons=[f"no real bars for {', '.join(missing)}; not backtested"],
                warnings=[f"no_real_bars:{','.join(missing)}"],
            )
            for candidate in candidates
        ]
    else:
        evaluations = [
            evaluate_theme_candidate(config, candidate, bars_by_symbol) for candidate in candidates
        ]

    # Only a real-engine PASS survives; NOT_BACKTESTABLE / UNTESTED never can.
    survivors = [
        item
        for item in sorted(evaluations, key=lambda ev: ev.sort_score, reverse=True)
        if item.status == "PASS" and item.evaluation_source == REAL_ENGINE_SOURCE
    ]
    status = NO_REAL_BARS_STATUS if missing else ("PASS" if survivors else "WARN")

    result = ThemeRunResult(
        run_id=run_id,
        config=config,
        candidates=candidates,
        evaluations=evaluations,
        survivors=[] if missing else survivors,
        report_paths={},
        quant_persist_status="PENDING",
        feedback_path="",
        started_at=started_at,
        finished_at=utc_now_iso(),
        status=status,
        errors=errors,
        evaluation_basis=evaluation_basis(evaluations),
        missing_bars_symbols=missing,
    )

    result.report_paths = write_theme_reports(live_root, result, register=False)
    result.quant_persist_status = persist_theme_run(live_root.parent, result)
    result.feedback_path = write_theme_feedback(live_root, result)
    result.finished_at = utc_now_iso()
    # Rewritten so the stored report carries the persist status and feedback path.
    result.report_paths = write_theme_reports(live_root, result)
    return result
