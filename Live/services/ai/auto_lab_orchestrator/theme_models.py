"""Data model of Auto Lab's Theme run mode (bd ReEquity-3d0.7).

A Theme run takes a theme and a symbol list, generates candidates from the
theme families (``theme_candidates``), backtests each on Auto Lab's real
StrategyEngine/BackTestEngine path, gates them with the relative drawdown rule
(``drawdown_gate``) and Auto Lab's scorecard, persists the run to the typed
quant schema and writes memory feedback.

Honesty rules carried over from the Research Loop and pinned by tests:

* a symbol with no usable cached bars blocks the whole run
  (``NO_REAL_BARS_STATUS``, missing symbols listed; bd ReEquity-1nh);
* a candidate the engine never ran is ``NOT_BACKTESTABLE`` or ``UNTESTED``,
  carries no score, is never a survivor and teaches no lesson
  (bd ReEquity-ygs). There is no proxy scorer to fall back to;
* every persisted row id is scoped by ``run_id`` so a repeat theme is stored
  as a new run (bd ReEquity-9yl).
"""

from __future__ import annotations

import uuid
from dataclasses import asdict, dataclass, field
from typing import Any

from .models import StrategyCandidate, local_run_timestamp, utc_now_iso
from .symbols import normalize_symbols
from .theme_candidates import DEFAULT_THEME_SEED

#: Run status when any symbol has no usable cached bars (bd ReEquity-1nh).
NO_REAL_BARS_STATUS = "NO_REAL_BARS"

#: Honest statuses for a candidate the engine never ran (bd ReEquity-ygs).
#: Neither is PASS, so neither can be a survivor or lift the run status.
NOT_BACKTESTABLE_STATUS = "NOT_BACKTESTABLE"
UNTESTED_STATUS = "UNTESTED"
NOT_REAL_EVALUATED_STATUSES = frozenset({NOT_BACKTESTABLE_STATUS, UNTESTED_STATUS})

#: ``evaluation_source`` of a candidate the real engine backtested. The value
#: is what the Experiments tab badges as REAL (services/experiments/ui.py),
#: and rows persisted before this mode existed carry it too.
REAL_ENGINE_SOURCE = "real_backtest_engine_adapter"
#: ``evaluation_source`` of a candidate the engine never ran.
NOT_BACKTESTED_SOURCE = "not_backtested"

#: Share of symbols that must pass for a candidate to survive.
MIN_UNIVERSE_PASS_RATE = 0.34


def make_theme_run_id() -> str:
    return f"theme_{local_run_timestamp()}_{uuid.uuid4().hex[:8]}"


@dataclass
class ThemeRunConfig:
    theme: str = "AI infrastructure semiconductors"
    symbols: list[str] = field(default_factory=lambda: ["AMD", "NVDA", "SMH"])
    max_candidates: int = 10
    #: Aggregate trade count a candidate needs across all symbols.
    min_trades: int = 10
    # Drawdown gate, relative to each symbol's own buy-and-hold over the same
    # bars (bd ReEquity-e0i): the strategy's max drawdown must be no worse than
    # this fraction of buy-and-hold's. See drawdown_gate.py.
    max_drawdown_vs_buy_hold: float = 0.75
    timeframe: str = "1d"
    seed: str = DEFAULT_THEME_SEED
    # Simulated capital and sizing, defaulted to the Auto Lab tab's own
    # defaults and applied through sizing.apply_simulation_sizing_to_candidate.
    # Sizing is part of the evaluation contract (bd ReEquity-7ti.10): the
    # engine's own default of one share reports a return near zero.
    initial_cash: float = 12_000.0
    target_cash: float = 24_000.0
    sizing_mode: str = "percent_cash_exposure"
    cash_exposure_pct: float = 95.0
    fixed_quantity: int = 10
    #: Auto Lab's fixed-candidate rolling windows (walk_forward_runner).
    rolling_windows: int = 3
    #: ``Live/`` of the checkout to read bars from and write results under.
    live_root: str | None = None
    mode: str = "simulation_only"

    def normalized_symbols(self) -> list[str]:
        return normalize_symbols(self.symbols)

    def to_dict(self) -> dict[str, Any]:
        data = asdict(self)
        data["symbols"] = self.normalized_symbols()
        return data


@dataclass
class ThemeSymbolResult:
    """One candidate on one symbol, in FRACTIONS (the engine reports percent)."""

    symbol: str
    total_return: float
    sharpe: float
    max_drawdown: float
    win_rate: float
    trade_count: int
    profit_factor: float
    data_quality: str
    warnings: list[str] = field(default_factory=list)
    # The drawdown gate's reference and verdict (bd ReEquity-e0i). None means
    # "not measured", which the gate treats as a failure, never as a pass.
    buy_hold_max_drawdown: float | None = None
    drawdown_limit: float | None = None
    # Auto Lab scorecard verdict for this symbol.
    score: float = 0.0
    grade: str = ""
    research_pass: bool = False
    fail_reasons: list[str] = field(default_factory=list)
    rolling: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class ThemeEvaluation:
    candidate: StrategyCandidate
    symbol_results: list[ThemeSymbolResult]
    aggregate_metrics: dict[str, Any]
    walk_forward_metrics: dict[str, Any]
    universe_metrics: dict[str, Any]
    score: float | None
    status: str
    rejection_reasons: list[str]
    warnings: list[str]
    evaluated_at: str = field(default_factory=utc_now_iso)

    @property
    def evaluation_source(self) -> str:
        return str(self.aggregate_metrics.get("evaluation_source") or "")

    @property
    def sort_score(self) -> float:
        """Ranking key: unscored (never backtested) candidates sort last."""
        return float(self.score) if self.score is not None else float("-inf")

    def to_dict(self) -> dict[str, Any]:
        return {
            "candidate": self.candidate.to_dict(),
            "symbol_results": [item.to_dict() for item in self.symbol_results],
            "aggregate_metrics": dict(self.aggregate_metrics),
            "walk_forward_metrics": dict(self.walk_forward_metrics),
            "universe_metrics": dict(self.universe_metrics),
            "score": self.score,
            "status": self.status,
            "rejection_reasons": list(self.rejection_reasons),
            "warnings": list(self.warnings),
            "evaluated_at": self.evaluated_at,
        }


@dataclass
class ThemeRunResult:
    run_id: str
    config: ThemeRunConfig
    candidates: list[StrategyCandidate]
    evaluations: list[ThemeEvaluation]
    survivors: list[ThemeEvaluation]
    report_paths: dict[str, str]
    quant_persist_status: str
    feedback_path: str
    started_at: str
    finished_at: str
    status: str
    errors: list[str] = field(default_factory=list)
    #: "real" (every candidate backtested), "mixed", or "none".
    evaluation_basis: str = "none"
    #: Symbols with no usable cached bars; non-empty means NO_REAL_BARS.
    missing_bars_symbols: list[str] = field(default_factory=list)

    def ranked(self) -> list[ThemeEvaluation]:
        return sorted(self.evaluations, key=lambda item: item.sort_score, reverse=True)

    def to_dict(self) -> dict[str, Any]:
        return {
            "run_id": self.run_id,
            "config": self.config.to_dict(),
            "candidates": [item.to_dict() for item in self.candidates],
            "evaluations": [item.to_dict() for item in self.evaluations],
            "survivors": [item.to_dict() for item in self.survivors],
            "report_paths": dict(self.report_paths),
            "quant_persist_status": self.quant_persist_status,
            "feedback_path": self.feedback_path,
            "started_at": self.started_at,
            "finished_at": self.finished_at,
            "status": self.status,
            "errors": list(self.errors),
            "evaluation_basis": self.evaluation_basis,
            "missing_bars_symbols": list(self.missing_bars_symbols),
        }
