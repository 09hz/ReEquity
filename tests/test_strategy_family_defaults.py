"""A strategy family's shipped parameters must be able to trade.

bd ReEquity-7ti.7. A family whose defaults can never open a position is recorded
by the Research Loop as rejected for too few trades, which reads as "tested and
did not work" when the strategy was never expressible.
"""
from __future__ import annotations

import random

import pandas as pd
import pytest

from core.StrategyEngine import StrategyEngine
from services.research_loop.models import ResearchLoopConfig, StrategyCandidate
from services.research_loop.strategy_candidate_generator import (
    FAMILIES,
    generate_strategy_candidates,
)
from services.research_loop.strategy_script_builder import build_strategy_script

#: Families with no script at all, by design. A new family must either trade or
#: be added here deliberately.
INEXPRESSIBLE_FAMILIES = {"relative_strength_rotation"}

#: Below this an RSI entry is deep oversold, which a trend filter all but excludes.
DEEP_OVERSOLD_RSI = 40


def _random_walk(seed: int, count: int = 300) -> pd.DataFrame:
    rng = random.Random(seed)
    price = 100.0
    rows = []
    for index in range(count):
        open_ = price
        close = max(1.0, price * (1.0 + rng.gauss(0.0005, 0.015)))
        rows.append(
            {
                "time": pd.Timestamp("2024-01-01") + pd.Timedelta(days=index),
                "open": open_,
                "high": max(open_, close) * (1.0 + rng.random() * 0.01),
                "low": min(open_, close) * (1.0 - rng.random() * 0.01),
                "close": close,
                "volume": 1_000_000,
            }
        )
        price = close
    return pd.DataFrame(rows)


def _sides(family: str, parameters: dict, frame: pd.DataFrame) -> list[str]:
    candidate = StrategyCandidate(
        candidate_id=f"test_{family}",
        strategy_name=family,
        strategy_family=family,
        hypothesis="",
        symbols=["AMD"],
        timeframe="1d",
        parameters=dict(parameters),
    )
    built = build_strategy_script(candidate, bar_count=len(frame))
    assert built.supported, f"{family} has no script: {built.reason}"

    result = StrategyEngine().run(built.script, frame)
    assert result.errors == [], f"{built.script}\nerrors={result.errors}"
    return [signal.side for signal in result.signals]


@pytest.mark.parametrize(
    "spec",
    [s for s in FAMILIES if s["family"] not in INEXPRESSIBLE_FAMILIES],
    ids=lambda spec: spec["family"],
)
def test_shipped_base_parameters_buy_and_sell(spec):
    # Seed 7: trend_pullback trades rarely, and on seed 99 its one position is
    # still open when the data ends.
    sides = _sides(spec["family"], spec["base"], _random_walk(7))

    assert "BUY" in sides, f"{spec['family']} defaults never enter"
    assert "SELL" in sides, f"{spec['family']} defaults never exit"


def _emitted_candidates() -> list[StrategyCandidate]:
    candidates = []
    for seed in range(5):
        config = ResearchLoopConfig(
            symbols=["AMD"], max_candidates=len(FAMILIES) * 10, seed=f"seed-{seed}"
        )
        candidates.extend(generate_strategy_candidates(config))
    return candidates


def test_no_candidate_pairs_a_trend_filter_with_a_deep_oversold_entry():
    guarded = [
        c for c in _emitted_candidates()
        if c.parameters.get("trend_filter") and "rsi_entry" in c.parameters
    ]

    assert guarded, "no trend-filtered RSI candidate was generated"
    for candidate in guarded:
        assert candidate.parameters["rsi_entry"] >= DEEP_OVERSOLD_RSI, candidate.parameters


@pytest.mark.parametrize("walk_seed", [99, 7])
def test_every_mean_reversion_variant_buys_and_sells(walk_seed):
    """The generator shifts the base, so the variants must trade too."""
    frame = _random_walk(walk_seed)
    variants = {
        c.parameters["rsi_entry"]: c.parameters
        for c in _emitted_candidates()
        if c.strategy_family == "mean_reversion_guarded"
    }

    assert len(variants) == 5, f"expected all five shifts, got {sorted(variants)}"
    for parameters in variants.values():
        sides = _sides("mean_reversion_guarded", parameters, frame)
        assert "BUY" in sides and "SELL" in sides, (parameters, sides)
