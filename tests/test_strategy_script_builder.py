"""A StrategyCandidate must become a runnable Strategy Language script.

bd ReEquity-7ti.1 (defect D2). ``StrategyCandidate`` carries a
``strategy_family`` and a ``parameters`` dict but no script, and nothing in the
repo converted one into the other. ``StrategyEngine.run(script, bars)``
therefore had nothing to run, so even with bars and signals plumbed correctly
the "real" evaluation would produce zero signals and zero trades — a result
that looks like a tested-and-rejected strategy rather than a missing feature.

These tests assert on the ENGINE's behaviour, not on script text. Asserting
that a generated script contains some substring would pass happily for a script
the parser rejects; the grammar has many forms that parse cleanly and yield
nothing. The two non-negotiable checks are therefore
``result.errors == []`` and a non-zero signal count, both measured by running
the real parser.

Grammar constraints that shape the builder, each verified against
Live/core/StrategyEngine.py:

  * ``open`` is in BLOCKED_WORDS (:136). Any line mentioning it dies with
    "Blocked unsafe token". Bar opens are unusable from a script.
  * ``ast.BinOp`` is not whitelisted (:1270-1397): there is NO arithmetic.
    Z-scores, ATR ratios and percentage bands cannot be expressed, so families
    parameterised that way must be approximated and the unused parameters
    reported rather than silently dropped.
  * ``ast.UnaryOp(USub)`` is rejected: no negative numbers anywhere.
  * Indicator calls take exactly ``(source, integer_length)`` with no internal
    whitespace, and the source must be a registered series.
  * POSITION_AWARE_SIGNALS is True (:194): once long, only sell rules are
    evaluated, so a script without a reachable sell rule emits at most ONE
    signal for the whole run.
  * An indicator length >= the bar count produces an all-NaN series which is
    filled with False (:1079) — zero signals, no error.
"""
from __future__ import annotations

import pandas as pd
import pytest

from core.StrategyEngine import StrategyEngine
from services.research_loop.models import ResearchLoopConfig
from services.research_loop.strategy_candidate_generator import (
    FAMILIES,
    generate_strategy_candidates,
)
from services.research_loop.strategy_script_builder import build_strategy_script


EXPRESSIBLE = [
    "momentum_breakout",
    "trend_pullback",
    "volatility_compression",
    "mean_reversion_guarded",
]
#: Families whose SHIPPED DEFAULTS actually open a position. Separated from
#: EXPRESSIBLE because "the builder emits a valid script" and "these parameters
#: can trade" are different claims, and conflating them would force the script
#: templates to be tuned until the committed fixture happened to trade — which
#: is fixture-fitting, not testing.
#:
#: mean_reversion_guarded is absent deliberately, not by oversight: its
#: defaults are mutually exclusive. See
#: test_mean_reversion_guarded_defaults_are_non_firing and bd ReEquity-7ti.7.
FIRES_WITH_SHIPPED_DEFAULTS = [
    "momentum_breakout",
    "trend_pullback",
    "volatility_compression",
]
NOT_EXPRESSIBLE = ["relative_strength_rotation"]


@pytest.fixture(scope="module")
def candidates() -> dict:
    """One candidate per family, built by the real generator."""
    config = ResearchLoopConfig(symbols=["AMD"], max_candidates=len(FAMILIES))
    return {c.strategy_family: c for c in generate_strategy_candidates(config)}


def test_every_family_is_accounted_for(candidates):
    """No family may be silently unhandled."""
    assert set(candidates) == set(EXPRESSIBLE) | set(NOT_EXPRESSIBLE)


@pytest.mark.parametrize("family", EXPRESSIBLE)
def test_script_parses_without_errors(family, candidates, bars):
    built = build_strategy_script(candidates[family], bar_count=len(bars))

    assert built.supported, f"{family} should be expressible: {built.reason}"

    result = StrategyEngine().run(built.script, bars)

    assert result.errors == [], (
        f"{family} produced a script the parser rejected:\n{built.script}\n"
        f"errors={result.errors}"
    )


@pytest.mark.parametrize("family", FIRES_WITH_SHIPPED_DEFAULTS)
def test_script_produces_signals_on_both_sides(family, candidates, bars):
    """A reachable sell rule, not just an entry.

    POSITION_AWARE_SIGNALS means a script with no reachable sell emits exactly
    one signal all run and then goes quiet — which reads as a strategy that
    barely trades rather than a broken script.
    """
    built = build_strategy_script(candidates[family], bar_count=len(bars))
    result = StrategyEngine().run(built.script, bars)

    sides = [s.side for s in result.signals]

    assert len(sides) > 1, (
        f"{family} produced {len(sides)} signal(s); a script with no reachable "
        f"sell rule caps out at one.\n{built.script}"
    )
    assert "BUY" in sides, f"{family} never enters:\n{built.script}"
    assert "SELL" in sides, f"{family} never exits:\n{built.script}"


def test_mean_reversion_guarded_defaults_are_non_firing(candidates, bars):
    """Pins a product defect, not a builder defect. bd ReEquity-7ti.7.

    The family ships ``rsi_entry: 34`` together with ``trend_filter: True``,
    and those are mutually exclusive: an RSI below 34 does not occur while
    price is above its 50-period EMA, because a deep oversold reading IS a
    downtrend. On the committed fixture, 42 bars had close>ema50 and 8 bars had
    RSI<34, and the intersection was EMPTY. The same held on two independent
    300-bar random walks, and across four different faithful formulations
    (plain threshold, recovery crossover, looser threshold, looser trend).

    The script is therefore left FAITHFUL to the parameters. Tuning the
    template until this fixture traded would have hidden a real defect: the
    loop currently records these candidates as REJECTED for
    "aggregate_too_few_trades", which reads as "tested and did not work" when
    the truth is "never expressible".

    This test asserts the defect is still exactly as measured. When 7ti.7 is
    fixed, this test should start failing on the signal count — at which point
    move mean_reversion_guarded into FIRES_WITH_SHIPPED_DEFAULTS and delete
    this test rather than relaxing it.
    """
    built = build_strategy_script(candidates["mean_reversion_guarded"], bar_count=len(bars))
    result = StrategyEngine().run(built.script, bars)

    # The script itself must be VALID. That is what makes this a parameter
    # defect rather than a builder defect.
    assert built.supported
    assert result.errors == [], (
        f"the script is malformed, so this is a builder bug after all:\n"
        f"{built.script}\nerrors={result.errors}"
    )
    assert result.signals == [], (
        "mean_reversion_guarded now fires. If bd ReEquity-7ti.7 was fixed, move "
        "it into FIRES_WITH_SHIPPED_DEFAULTS and delete this test."
    )

    # The builder must SAY SO rather than silently emitting a dead strategy.
    assert any("never" in n.lower() or "non-firing" in n.lower() for n in built.notes), (
        f"builder emitted a provably non-firing script without warning: {built.notes}"
    )


@pytest.mark.parametrize("family", NOT_EXPRESSIBLE)
def test_cross_sectional_families_are_refused_not_faked(family, candidates):
    """Rotation needs ranking across symbols, which the language cannot do.

    The engine takes a single bars DataFrame and has no symbol dimension.
    Stacking several symbols long-format does not error — it silently
    interleaves them into one meaningless price series. Generating a
    plausible-looking script here would manufacture exactly that garbage.
    """
    built = build_strategy_script(candidates[family], bar_count=120)

    assert not built.supported
    assert built.script == ""
    assert "cross-sectional" in built.reason.lower() or "rank" in built.reason.lower()


@pytest.mark.parametrize("family", EXPRESSIBLE)
def test_never_references_the_blocked_open_series(family, candidates, bars):
    """`open` is a blocked token; using it kills the whole line."""
    built = build_strategy_script(candidates[family], bar_count=len(bars))

    import re

    assert not re.search(r"\bopen\b", built.script), (
        f"{family} references the blocked `open` series:\n{built.script}"
    )


@pytest.mark.parametrize("family", EXPRESSIBLE)
def test_parameters_are_either_used_or_explicitly_reported_unused(family, candidates, bars):
    """Every candidate parameter must be accounted for.

    This is the integrity check. The language has no arithmetic, so parameters
    like `entry_z` and `atr_quantile` cannot be honoured. If those are dropped
    silently, the loop appears to be searching a parameter space it is in fact
    ignoring, and variant-to-variant score differences become noise presented
    as optimisation.
    """
    candidate = candidates[family]
    built = build_strategy_script(candidate, bar_count=len(bars))

    accounted = set(built.used_parameters) | set(built.ignored_parameters)
    missing = set(candidate.parameters) - accounted

    assert not missing, f"{family} silently dropped parameters: {sorted(missing)}"

    for name, reason in built.ignored_parameters.items():
        assert reason.strip(), f"{family} ignored {name} with no stated reason"


@pytest.mark.parametrize("family", EXPRESSIBLE)
def test_indicator_lengths_are_clamped_below_the_bar_count(family, candidates):
    """A length >= the bar count yields an all-NaN series and zero signals.

    Verified silently: `ta.ema(close, 500)` on 220 bars produces no signals and
    no error. The committed fixture is 120 bars while `trend_pullback` defaults
    to `slow_ma: 100`, so this is not hypothetical.
    """
    import re

    built = build_strategy_script(candidates[family], bar_count=60)

    lengths = [int(n) for n in re.findall(r",\s*(\d+)\)", built.script)]
    assert lengths, f"{family} script has no indicator lengths to check"
    assert max(lengths) < 60, (
        f"{family} emitted indicator length {max(lengths)} for a 60-bar frame; "
        f"it would silently produce an all-NaN series.\n{built.script}"
    )


def test_a_clamped_script_still_runs_on_a_short_frame(candidates, bars):
    """The clamp must produce a WORKING script, not merely a smaller number."""
    short = bars.head(60).reset_index(drop=True)
    built = build_strategy_script(candidates["trend_pullback"], bar_count=len(short))

    result = StrategyEngine().run(built.script, short)

    assert result.errors == [], built.script
    assert len(result.signals) > 1, (
        f"clamped script went quiet on a 60-bar frame:\n{built.script}"
    )
    assert "clamped" in " ".join(built.notes).lower(), (
        "lengths were clamped but that was not recorded in notes"
    )
