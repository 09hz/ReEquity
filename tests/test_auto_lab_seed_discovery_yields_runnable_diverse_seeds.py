"""Strategy seed discovery yields runnable, diverse seeds and no documentation files.

Ported from the hand-run ``seed_discovery_self_test.py`` (bd ReEquity-37j.7).
Discovery scans the real ``Live/`` tree for example strategy files. That is
read-only, so it is kept: the point is that real example files in the repo
parse and run.
"""

from __future__ import annotations

import pytest

from core.StrategyEngine import StrategyEngine
from services.ai.auto_lab_orchestrator.mutator import (
    generate_mutations_for_parents,
    preview_parameter_mutations,
)
from services.ai.auto_lab_orchestrator.sample_data import make_sample_bars_dataframe
from services.ai.auto_lab_orchestrator.seed_library import (
    built_in_seed_candidates,
    discover_strategy_seed_candidates,
)

SYMBOL = "AMD"
EXPECTED_FAMILIES = {
    "crossover",
    "rsi_mean_reversion",
    "bollinger_mean_reversion",
    "roc_momentum",
    "adx_trend",
    "supertrend",
}


@pytest.fixture(scope="module")
def built_ins():
    return built_in_seed_candidates(symbol=SYMBOL)


@pytest.fixture(scope="module")
def seeds(live_root):
    return discover_strategy_seed_candidates(
        live_root=live_root, symbol=SYMBOL, max_examples=12, include_built_ins=True
    )


def test_built_in_seeds_cover_every_strategy_family(built_ins):
    assert EXPECTED_FAMILIES.issubset({seed.family for seed in built_ins})


def test_every_discovered_seed_has_a_script_that_runs_without_errors(seeds):
    assert seeds
    bars = make_sample_bars_dataframe(symbol=SYMBOL, days=260)
    engine = StrategyEngine()
    for seed in seeds:
        assert seed.script, seed.candidate_id
        result = engine.run(seed.script, bars)
        assert not result.errors, f"{seed.candidate_id}: {result.errors}"


def test_documentation_files_are_not_mistaken_for_strategies(seeds):
    doc_tokens = ("requirements", "changelog", "language", "readme")
    leaked = [s.candidate_id for s in seeds if any(t in s.candidate_id.lower() for t in doc_tokens)]
    assert leaked == []


def test_mutation_previews_include_a_structural_change(built_ins):
    mutations = preview_parameter_mutations(built_ins[0], max_mutations=4)
    assert mutations
    assert any("structural" in mutation.tags for mutation in mutations)


def test_mutations_spread_across_families(built_ins):
    mutations = generate_mutations_for_parents(
        built_ins, max_mutations_per_parent=3, max_total=len(built_ins)
    )
    families = {mutation.family for mutation in mutations}
    assert len(families) >= min(5, len(built_ins)), families
