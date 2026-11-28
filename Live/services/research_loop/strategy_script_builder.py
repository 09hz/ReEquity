"""Turn a ``StrategyCandidate`` into a runnable Strategy Language script.

bd ReEquity-7ti.1 (defect D2). A candidate carries a ``strategy_family`` and a
``parameters`` dict; ``StrategyEngine.run`` needs script text. Nothing bridged
the two, so the Research Loop's "real" path had nothing to execute.

WHY THE TEMPLATES LOOK CRUDE
----------------------------
The Strategy Language is far narrower than the families' parameter names
suggest, and every limit below was verified by running the parser in
Live/core/StrategyEngine.py rather than read off a doc:

* **No arithmetic at all.** ``ast.BinOp`` is not in the expression whitelist
  (:1270-1397), so ``close + 1``, ``atr < atrSlow * 0.8`` and
  ``close > ema * 1.04`` are all rejected. Z-scores, ATR ratios and percentage
  bands are therefore inexpressible, and the families parameterised in those
  terms (``entry_z``, ``atr_quantile``, ``pullback_pct``) must be approximated
  with a comparison between two series.
* **No negative numbers.** ``UnaryOp(USub)`` is rejected, so a threshold can
  never be negative.
* **``open`` is a blocked token** (:136). Mentioning it anywhere kills the
  line with "Blocked unsafe token", so bar opens are simply unavailable.
* **Indicator calls are exactly ``(source, integer_length)``** with no internal
  whitespace (ASSIGN_RE :98-104), the length must be a bare positive int, and
  nesting requires a named intermediate.
* **``close > ta.highest(high, N)`` can never be true**, because ``highest``
  includes the current bar and ``close <= high``. Breakouts must be written
  ``high > ta.highest(close, N)``.
* **POSITION_AWARE_SIGNALS is True** (:194). Once long, only sell rules are
  evaluated, so every template below must carry a reachable sell rule or it
  emits exactly one signal for the entire run.
* **A length >= the bar count** gives an all-NaN series filled with False
  (:1079): zero signals, no error. Hence ``bar_count`` and the clamp.

THE HONESTY REQUIREMENT
-----------------------
Because several parameters cannot be honoured, every parameter is reported as
either used or ignored-with-a-reason. Dropping them silently would make the
loop appear to search a parameter space it is actually ignoring, turning
variant-to-variant score differences into noise presented as optimisation.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from .models import StrategyCandidate


#: Smallest useful indicator length.
MIN_LENGTH = 2

#: An indicator length must stay well inside the frame or it is all-NaN. A
#: third of the bars keeps a long moving average meaningful while leaving
#: enough non-NaN bars for a rule to fire.
MAX_LENGTH_FRACTION = 3


@dataclass
class StrategyScript:
    """A generated script plus a full account of what it did with the inputs."""

    family: str
    script: str
    supported: bool
    reason: str = ""
    used_parameters: dict[str, Any] = field(default_factory=dict)
    ignored_parameters: dict[str, str] = field(default_factory=dict)
    notes: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "family": self.family,
            "script": self.script,
            "supported": self.supported,
            "reason": self.reason,
            "used_parameters": dict(self.used_parameters),
            "ignored_parameters": dict(self.ignored_parameters),
            "notes": list(self.notes),
        }


#: Parameters no template can honour, and why. Keyed by parameter name.
#: Stated once here so the reason travels with the result instead of living in
#: a comment nobody reads.
_INEXPRESSIBLE = {
    "entry_z": "z-score thresholds need arithmetic (mean/stdev); the language has no BinOp",
    "exit_z": "z-score thresholds need arithmetic; the language has no BinOp",
    "atr_stop": "an ATR-multiple stop needs price +/- atr*k; the language has no BinOp",
    "atr_quantile": "quantile of a series is not an available function",
    "pullback_pct": "a percentage band needs ema*(1-pct); the language has no BinOp",
    "max_hold_days": "no bar-index or holding-period variable exists in the language",
    "rebalance_days": "no bar-index or scheduling primitive exists in the language",
    "top_n": "ranking across symbols is not expressible",
    "rank_window": "ranking across symbols is not expressible",
    "risk_weighted": "position sizing is a backtest-engine concern, not script syntax",
    "volume_filter": "used as a boolean switch, not a numeric parameter",
    "trend_filter": "used as a boolean switch, not a numeric parameter",
    "simulation_only": "a safety flag for the engine, not a strategy parameter",
    "variant": "identifies the candidate; not a strategy parameter",
}


class _Lengths:
    """Clamps indicator lengths into the range the frame can actually support."""

    def __init__(self, bar_count: int | None):
        self.bar_count = bar_count
        self.clamped: list[str] = []

    def __call__(self, name: str, value: Any, default: int) -> int:
        try:
            length = int(float(value))
        except Exception:
            length = default

        original = length
        length = max(MIN_LENGTH, length)

        if self.bar_count:
            ceiling = max(MIN_LENGTH, int(self.bar_count) // MAX_LENGTH_FRACTION)
            if length > ceiling:
                length = ceiling

        if length != original:
            self.clamped.append(f"{name}:{original}->{length}")
        return length


def _momentum_breakout(params: dict[str, Any], L: _Lengths) -> tuple[str, dict[str, Any]]:
    """Breakout above the recent high, confirmed by positive rate of change.

    Approximates the family's z-score entry: without arithmetic the closest
    expressible statement of "unusually strong" is "above the N-bar high while
    momentum is positive".
    """
    lookback = L("lookback", params.get("lookback"), 20)
    exit_len = max(MIN_LENGTH, lookback // 2)
    script = "\n".join(
        [
            f"hh = ta.highest(close,{lookback})",
            f"mom = ta.roc(close,{max(MIN_LENGTH, lookback // 2)})",
            f"exitMa = ta.ema(close,{exit_len})",
            # high > highest(close) — NOT close > highest(high), which can
            # never be true because highest includes the current bar.
            "brk = high > hh",
            "momOk = mom > 0",
            "buy when brk and momOk",
            "sell when ta.crossunder(close, exitMa)",
        ]
    )
    return script, {"lookback": lookback}


def _trend_pullback(params: dict[str, Any], L: _Lengths) -> tuple[str, dict[str, Any]]:
    """Long while the fast MA leads the slow MA, entering as price recovers."""
    fast = L("fast_ma", params.get("fast_ma"), 20)
    slow = L("slow_ma", params.get("slow_ma"), 100)
    if slow <= fast:
        slow = min(fast * 2, max(fast + 1, slow))
        L.clamped.append(f"slow_ma:raised_above_fast_ma->{slow}")
    rsi_period = 14
    script = "\n".join(
        [
            f"fast = ta.ema(close,{fast})",
            f"slow = ta.ema(close,{slow})",
            f"r = ta.rsi(close,{rsi_period})",
            "upTrend = fast > slow",
            "recover = ta.crossover(close, fast)",
            f"notWeak = r > {int(params.get('rsi_floor', 42))}",
            "buy when upTrend and recover and notWeak",
            "sell when ta.crossunder(fast, slow)",
        ]
    )
    return script, {"fast_ma": fast, "slow_ma": slow, "rsi_floor": int(params.get("rsi_floor", 42)), "rsi_period": rsi_period}


def _volatility_compression(params: dict[str, Any], L: _Lengths) -> tuple[str, dict[str, Any]]:
    """ATR below its own average (compression), then a breakout (expansion).

    The family's ``atr_quantile`` is inexpressible, so compression is stated as
    "ATR below a longer average of ATR" — a comparison of two series, which is
    the strongest form the grammar allows.
    """
    compression = L("compression_window", params.get("compression_window"), 15)
    breakout = L("breakout_window", params.get("breakout_window"), 30)
    slow_atr = L("atr_average_window", max(compression * 2, compression + 1), 50)
    script = "\n".join(
        [
            f"atrFast = ta.atr(close,{compression})",
            f"atrSlow = ta.sma(atrFast,{slow_atr})",
            f"hh = ta.highest(close,{breakout})",
            f"exitMa = ta.ema(close,{max(MIN_LENGTH, breakout // 2)})",
            "squeeze = atrFast < atrSlow",
            "expand = high > hh",
            "buy when squeeze and expand",
            "sell when ta.crossunder(close, exitMa)",
        ]
    )
    return script, {
        "compression_window": compression,
        "breakout_window": breakout,
        "atr_average_window": slow_atr,
    }


def _mean_reversion_guarded(params: dict[str, Any], L: _Lengths) -> tuple[str, dict[str, Any]]:
    """Oversold entry, gated by an uptrend, exiting on recovery.

    Left FAITHFUL to the candidate's parameters even though the shipped
    defaults provably never fire — see ``_non_firing_notes`` and bd
    ReEquity-7ti.7. Tuning the template until a test fixture traded would hide
    a real defect in the family's defaults.
    """
    rsi_period = L("rsi_period", params.get("rsi_period"), 14)
    entry = int(params.get("rsi_entry", 34))
    exit_level = int(params.get("rsi_exit", 52))
    if exit_level <= entry:
        exit_level = entry + 1
    fast = L("trend_fast", 20, 20)
    slow = L("trend_slow", 50, 50)
    if slow <= fast:
        slow = fast + 1
    script = "\n".join(
        [
            f"r = ta.rsi(close,{rsi_period})",
            f"emaFast = ta.ema(close,{fast})",
            f"emaSlow = ta.ema(close,{slow})",
            "upTrend = emaFast > emaSlow",
            f"oversold = r < {entry}",
            f"recovered = r > {exit_level}",
            "buy when upTrend and oversold",
            "sell when recovered",
        ]
    )
    return script, {
        "rsi_period": rsi_period,
        "rsi_entry": entry,
        "rsi_exit": exit_level,
        "trend_fast": fast,
        "trend_slow": slow,
    }


#: RSI entry threshold below which a trend-filtered mean-reversion rule is
#: empirically dead. Measured on the committed 120-bar fixture and two
#: independent 300-bar random walks: a trend guard combined with an RSI entry
#: at 34 produced ZERO signals in every case and across four formulations,
#: because a deep oversold reading IS a downtrend. A pullback in an uptrend is
#: a mild dip (45-50), which is what the family's own hypothesis describes.
TREND_GUARDED_RSI_FLOOR = 40


def _non_firing_notes(family: str, params: dict[str, Any], used: dict[str, Any]) -> list[str]:
    """Statically detectable reasons a valid script will never open a position.

    The builder cannot know what the data does, but it CAN know that a
    parameter combination is self-defeating. Saying so beats emitting a script
    that the loop will later record as "rejected: too few trades", which reads
    as a tested-and-failed strategy rather than an unexpressible one.
    """
    notes: list[str] = []
    if family == "mean_reversion_guarded":
        entry = int(used.get("rsi_entry", params.get("rsi_entry", 34)))
        if params.get("trend_filter") and entry < TREND_GUARDED_RSI_FLOOR:
            notes.append(
                f"WARNING: this script will almost never fire. rsi_entry={entry} "
                f"combined with trend_filter is mutually exclusive — an RSI below "
                f"{TREND_GUARDED_RSI_FLOOR} does not occur while price leads its "
                f"long moving average. Measured as 0 signals on three independent "
                f"frames. See bd ReEquity-7ti.7."
            )
    return notes


_BUILDERS = {
    "momentum_breakout": _momentum_breakout,
    "trend_pullback": _trend_pullback,
    "volatility_compression": _volatility_compression,
    "mean_reversion_guarded": _mean_reversion_guarded,
}

#: Families the language genuinely cannot express, with the reason reported to
#: the caller. ``relative_strength_rotation`` is the important one: the engine
#: takes a single bars DataFrame and has no symbol dimension, and feeding it
#: several symbols stacked long-format does NOT error — it interleaves them
#: into one meaningless price series and emits signals from the result. A
#: plausible-looking script here would manufacture exactly that garbage.
_REFUSED = {
    "relative_strength_rotation": (
        "cross-sectional ranking across symbols is not expressible: "
        "StrategyEngine.run takes one bars DataFrame, has no symbol dimension, "
        "and provides no rank/percentile primitive. Stacking symbols silently "
        "interleaves them into a fake price series. This family needs an "
        "orchestration layer above the engine, not script syntax."
    ),
}


def build_strategy_script(
    candidate: StrategyCandidate, *, bar_count: int | None = None
) -> StrategyScript:
    """Build a runnable script for ``candidate``, or refuse with a reason.

    ``bar_count`` lets indicator lengths be clamped into the range the frame
    supports. Omitting it risks a script whose longest indicator never leaves
    its NaN warm-up period, which the engine reports as zero signals and no
    error.
    """
    family = str(getattr(candidate, "strategy_family", "") or "")
    params = dict(getattr(candidate, "parameters", None) or {})

    if family in _REFUSED:
        return StrategyScript(
            family=family,
            script="",
            supported=False,
            reason=_REFUSED[family],
            ignored_parameters={
                name: _INEXPRESSIBLE.get(name, "family is not expressible")
                for name in params
            },
        )

    builder = _BUILDERS.get(family)
    if builder is None:
        return StrategyScript(
            family=family,
            script="",
            supported=False,
            reason=f"no script template for strategy_family '{family}'",
            ignored_parameters={name: "unknown family" for name in params},
        )

    lengths = _Lengths(bar_count)
    script, used = builder(params, lengths)

    ignored = {
        name: _INEXPRESSIBLE.get(
            name, "not representable in the Strategy Language (no arithmetic)"
        )
        for name in params
        if name not in used
    }

    notes: list[str] = []
    if lengths.clamped:
        notes.append(
            "indicator lengths clamped to fit the frame: " + ", ".join(lengths.clamped)
        )
    notes.extend(_non_firing_notes(family, params, used))
    if ignored:
        notes.append(
            f"{len(ignored)} candidate parameter(s) could not be honoured; "
            "see ignored_parameters"
        )

    return StrategyScript(
        family=family,
        script=script,
        supported=True,
        reason="built",
        used_parameters=used,
        ignored_parameters=ignored,
        notes=notes,
    )
