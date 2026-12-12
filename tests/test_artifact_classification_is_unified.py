"""One classifier, not two.

`services/data_catalog/artifact_registry.py` and
`services/artifacts/output_router.py` used to carry independent copies of the
artifact classification heuristics and returned different answers for the same
file, so any query that joined the catalog to the managed artifact registry was
meaningless (bd ReEquity-5ut.2). These tests pin the collapse onto one
implementation:

* `test_both_entry_points_agree_on_every_path` is the discriminating test. It
  failed on 39 of 39 corpus paths before the unification.
* `test_output_router_has_not_regrown_its_own_classifier` guards the *mechanism*
  rather than the result. A behavioural test cannot see a reintroduced copy,
  because a correct copy agrees with the original.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from services.artifacts import output_router
from services.data_catalog import artifact_registry
from services.quant_schema.promote_artifacts import _category


# Representative corpus. Covers every branch of the branch table, both
# separator spellings, and the symbol/theme edge cases measured in the bead.
CORPUS = [
    "Live/data/catalog/data_catalog.sqlite",
    "Live/data/market_memory/NVDA_research_packet.json",
    "Live/data/market_memory/memory_report_TSLA.md",
    "Live/data/market_memory/mm_TSLA.json",
    "Live/data/market-memory/packet_AAPL.json",
    "Live/data/autolab_NVDA_result.json",
    "Live/data/auto_lab/run_MSFT.json",
    "Live/data/auto-lab/summary.md",
    "Live/data/walk_forward_AAPL.json",
    "Live/data/walk-forward/results_QQQ.csv",
    "Live/data/universe_run_2026.json",
    "Live/data/universe_runner/result_set.csv",
    "Live/data/backtest_SPY.json",
    "Live/data/back_test_QQQ.csv",
    "Live/data/back-test/equity.csv",
    "Live/data/strategy_ema_cross.json",
    "Live/data/diagnostic_report.md",
    "Live/data/diag_dump.json",
    "Live/data/newsroom_export_2026.json",
    "Live/data/news_digest.md",
    "Live/data/plain_notes.md",
    "Live/data/plain_payload.json",
    "Live/data/plain_table.csv",
    "Live/data/plain_blob.bin",
    "Live/data/archive.sqlite3",
    "Live/data/store.db",
    "Live/data/semiconductor_outlook_NVDA.md",
    "Live/data/ai_infrastructure_semiconductor_AVGO.json",
    "Live/data/consumer_discretionary_AMZN.json",
    "Live/data/cyber_threat_PANW.md",
    "Live/data/BRK.B_summary.json",
    "Live/data/nvda_lowercase.json",
    "Live/data/NOTES_AAPL.md",
    "Live/data/equity_curve_MSFT.png",
    "Live/data/exports/report.txt",
    "Live/data/market_memory/walk_forward_TSLA.json",
    "Live/data/newsroom/backtest_overlap.json",
    "Live/data/universe/strategy_overlap.csv",
    "Live/data/nested/deep/auto_lab/diag.json",
]


@pytest.mark.parametrize("raw", CORPUS)
def test_both_entry_points_agree_on_every_path(raw: str) -> None:
    """The discriminating test: 39 of 39 corpus paths disagreed before the fix.

    The router stores NULL where the registry returns "", which is the only
    permitted difference and is a storage convention, not a classification.
    """
    path = Path(raw)
    expected = (
        artifact_registry.source_module(path),
        artifact_registry.classify_artifact(path),
        artifact_registry.infer_symbol(path) or None,
        artifact_registry.infer_theme(path) or None,
    )
    assert output_router.classify_artifact(path) == expected


def test_output_router_has_not_regrown_its_own_classifier() -> None:
    """Structural guard. A correct duplicate would pass every behavioural test."""
    source = Path(output_router.__file__).read_text(encoding="utf-8")
    for fingerprint in (
        "def _extract_symbol",
        "def _extract_theme",
        "def _safe_lower_path",
        "noise = {",
        "known = [",
        "re.split",
    ):
        assert fingerprint not in source, (
            f"output_router.py contains {fingerprint!r}: the classifier "
            "duplicate has been reintroduced. Call "
            "services.data_catalog.artifact_registry.classify_all instead."
        )
    # Line-anchored: a bare `in source` check matches the substring "import re"
    # inside "import register_existing_file".
    lines = [line.strip() for line in source.splitlines()]
    assert "import re" not in lines, (
        "output_router.py imports `re` again: it has no regex of its own to run."
    )
    assert "classify_all" in source


def test_module_and_artifact_type_are_decided_together() -> None:
    """No path may get a module from one branch and a type from another."""
    for raw in CORPUS:
        path = Path(raw)
        module, artifact_type = artifact_registry._classify(path)
        assert module == artifact_registry.source_module(path)
        assert artifact_type == artifact_registry.classify_artifact(path)


# --- behaviours ported in from the retired implementation -------------------


@pytest.mark.parametrize(
    "raw, expected_type",
    [
        ("Live/data/autolab_NVDA_result.json", "auto_lab_result"),
        ("Live/data/auto_lab/run_MSFT.json", "auto_lab_result"),
        ("Live/data/auto-lab/summary.md", "auto_lab_result"),
        # The registry typed these as a bare json/csv export before the port.
        ("Live/data/market_memory/mm_TSLA.json", "market_memory_artifact"),
        ("Live/data/back_test_QQQ.csv", "backtest_result"),
        ("Live/data/back-test/equity.csv", "backtest_result"),
    ],
)
def test_ported_artifact_types(raw: str, expected_type: str) -> None:
    assert artifact_registry.classify_artifact(Path(raw)) == expected_type


@pytest.mark.parametrize(
    "raw, expected_module",
    [
        ("Live/data/walk_forward_AAPL.json", "walk_forward"),
        ("Live/data/universe_run_2026.json", "universe_runner"),
        ("Live/data/diagnostic_report.md", "diagnostics"),
        ("Live/data/strategy_ema_cross.json", "strategy_engine"),
    ],
)
def test_ported_module_vocabulary(raw: str, expected_module: str) -> None:
    """Four modules the registry typed correctly but reported as "" before."""
    assert artifact_registry.source_module(Path(raw)) == expected_module


def test_unrecognised_paths_get_a_named_module_not_an_empty_string() -> None:
    """An empty module renders as a blank row in the Data Library facet."""
    for raw in ("Live/data/plain_payload.json", "Live/data/plain_table.csv",
                "Live/data/plain_notes.md", "Live/data/plain_blob.bin"):
        assert artifact_registry.source_module(Path(raw)) == "data_catalog"


@pytest.mark.parametrize(
    "raw, expected_theme",
    [
        ("Live/data/market_memory/mm_TSLA.json", "Market memory"),
        ("Live/data/autolab_NVDA_result.json", "Auto lab"),
        ("Live/data/walk_forward_AAPL.json", "Walk forward"),
        ("Live/data/universe_run_2026.json", "Universe"),
        ("Live/data/backtest_SPY.json", "Backtest"),
        ("Live/data/newsroom_export_2026.json", "Newsroom"),
    ],
)
def test_activity_themes_are_derived_when_no_sector_theme_matches(
    raw: str, expected_theme: str
) -> None:
    assert artifact_registry.infer_theme(Path(raw)) == expected_theme


def test_a_sector_theme_still_wins_over_the_activity_theme() -> None:
    path = Path("Live/data/semiconductor_outlook_NVDA.md")
    assert artifact_registry.infer_theme(path) == "Semiconductors"


def test_paths_with_no_theme_at_all_stay_empty() -> None:
    for raw in ("Live/data/plain_payload.json", "Live/data/strategy_ema_cross.json",
                "Live/data/diagnostic_report.md"):
        assert artifact_registry.infer_theme(Path(raw)) == ""


def test_auto_lab_gets_a_tag() -> None:
    path = Path("Live/data/autolab_NVDA_result.json")
    assert "auto_lab" in artifact_registry.tags_for(path, "auto_lab_result")


# --- deliberately unchanged -------------------------------------------------


@pytest.mark.parametrize(
    "raw, expected_symbol",
    [
        ("Live/data/back_test_QQQ.csv", "QQQ"),
        ("Live/data/market_memory/mm_TSLA.json", "TSLA"),
        ("Live/data/BRK.B_summary.json", "BRK.B"),
    ],
)
def test_symbol_extraction_keeps_the_case_sensitive_behaviour(
    raw: str, expected_symbol: str
) -> None:
    """The retired version answered BACK, MM and BRK for these three.

    Unifying the classifiers deliberately did NOT adopt its uppercase-the-stem
    approach, which scored 13 false positives against 2. The remaining
    first-match-wins defect is bd ReEquity-5ut.15.
    """
    assert artifact_registry.infer_symbol(Path(raw)) == expected_symbol


def test_known_symbol_defects_are_pinned_not_fixed() -> None:
    """Documents a defect rather than asserting correctness. See bd ReEquity-5ut.15."""
    assert artifact_registry.infer_symbol(Path("Live/data/NOTES_AAPL.md")) == "NOTES"
    assert artifact_registry.infer_symbol(Path("Live/data/nvda_lowercase.json")) == ""


# --- the premise correction -------------------------------------------------


@pytest.mark.parametrize(
    "raw, expected_category",
    [
        ("Live/data/autolab_NVDA_result.json", "auto_lab"),
        ("Live/data/auto_lab/run_MSFT.json", "auto_lab"),
        ("Live/data/backtest_SPY.json", "backtest"),
        ("Live/data/walk_forward_AAPL.json", "walk_forward"),
        ("Live/data/universe_run_2026.json", "universe"),
        ("Live/data/strategy_ema_cross.json", "strategy"),
        ("Live/data/plain_payload.json", "research"),
    ],
)
def test_promotion_routing_survives_the_unification(
    raw: str, expected_category: str
) -> None:
    """Regression guard on the module/type pair that promotion keys off.

    bd ReEquity-5ut.2's note claimed that dropping the router's vocabulary would
    "lose auto-lab promotion routing" because promote_artifacts keys on exactly
    its strings. That is wrong, and
    `test_the_promotion_routing_premise_was_wrong` below proves it independently
    of either classifier: `_category` substring-matches over
    `module + " " + artifact_type` and accepts both "auto_lab" and "autolab", so
    the registry's own module value `ai_auto_lab` already contained a match.
    Nothing was ever at risk here.
    """
    path = Path(raw)
    module, artifact_type = artifact_registry._classify(path)
    assert _category({"module": module, "artifact_type": artifact_type}) == expected_category


def test_the_promotion_routing_premise_was_wrong() -> None:
    """Pins the fact, not the classifier: these are the PRE-unification pairs.

    Stated as literals so the claim stays checkable even though the code that
    produced them is gone. `ai_auto_lab`/`json_export` is what the registry
    returned for `autolab_NVDA_result.json` before the port, and it routed to
    the auto_lab category then exactly as it does now.
    """
    assert _category({"module": "ai_auto_lab", "artifact_type": "json_export"}) == "auto_lab"
    assert _category({"module": "", "artifact_type": "json_export"}) == "research"
