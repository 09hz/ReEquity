"""A file's ticker is chosen by score, not by which token comes first.

bd ReEquity-5ut.15. ``artifact_registry.infer_symbol`` returned the first
upper-case token of the stem, so ``NOTES_AAPL.md`` was catalogued under NOTES.
Candidates are now ranked: a member of the repo's existing symbol universe beats
a non-member, and the earlier token breaks ties. Only upper-case tokens are
candidates at all; uppercasing the stem first is the retired approach that
produced 13 false positives on a 39-path corpus.

ISOLATION: the catalog test runs against a TemporaryDirectory.
"""
from __future__ import annotations

import sqlite3
import tempfile
from pathlib import Path

import pytest

from services.data_catalog.artifact_registry import infer_symbol, known_symbols
from services.data_catalog.scanner import scan_data_folder
from services.data_catalog.storage import DataCatalogStore, default_data_catalog_paths


@pytest.mark.parametrize(
    "name, expected",
    [
        # The bead's verification matrix.
        ("back_test_QQQ.csv", "QQQ"),
        ("mm_TSLA.json", "TSLA"),
        ("BRK.B_summary.json", "BRK.B"),
        ("nvda_lowercase.json", ""),
        ("NOTES_AAPL.md", "AAPL"),
        # A known ticker later in the stem beats an unknown word earlier.
        ("NEWS_TSLA.md", "TSLA"),
        ("AI_NVDA_packet.json", "NVDA"),
        # Known only to the Auto Lab's symbol discovery / only to Market Memory.
        ("MEMO_FCX.md", "FCX"),
        ("MEMO_WFC.md", "WFC"),
        # Two known tickers: the earlier one.
        ("MS_GS_compare.md", "MS"),
        # Two unknown upper-case tokens: still the earlier one.
        ("ABC_DEF.json", "ABC"),
        # An unknown ticker standing alone is still found.
        ("PLTR_report.json", "PLTR"),
        # Lower-case words that are also tickers are never candidates.
        ("cat_report_now.json", ""),
        ("PLTR_nvda.json", "PLTR"),
        # File-stem noise is never a symbol, even when it is the only token.
        ("JSON_dump.json", ""),
    ],
)
def test_symbol_is_the_best_scored_upper_case_token(name: str, expected: str) -> None:
    assert infer_symbol(Path("Live/data") / name) == expected


def test_the_universe_is_the_one_the_auto_lab_already_uses() -> None:
    from services.ai.auto_lab_orchestrator.symbol_discovery import (
        LIQUID_RESEARCH_HINTS,
        PEER_MAP,
        THEME_MAP,
    )
    from services.ai.market_memory.symbol_hygiene import VALID_RESEARCH_SYMBOLS

    universe = known_symbols()
    assert set(LIQUID_RESEARCH_HINTS) <= universe
    assert set(VALID_RESEARCH_SYMBOLS) <= universe
    assert set(PEER_MAP) <= universe
    for pairs in (*PEER_MAP.values(), *THEME_MAP.values()):
        assert {symbol for symbol, _reason in pairs} <= universe


def test_a_rescan_moves_an_old_rows_symbol_to_the_scored_answer() -> None:
    """Rows catalogued under first-match-wins heal on the next scan, no migration."""
    with tempfile.TemporaryDirectory() as tmp:
        live_root = Path(tmp) / "Live"
        note = live_root / "data" / "research" / "NOTES_AAPL.md"
        note.parent.mkdir(parents=True)
        note.write_text("# Notes\n\nbody\n", encoding="utf-8")
        db_path = default_data_catalog_paths(live_root)["db_path"]
        store = DataCatalogStore(db_path)
        scan_data_folder(live_root, store=store)
        with sqlite3.connect(db_path) as conn:
            conn.execute("UPDATE data_artifacts SET symbol = 'NOTES'")

        scan_data_folder(live_root, store=store)

        with sqlite3.connect(db_path) as conn:
            symbols = [row[0] for row in conn.execute("SELECT symbol FROM data_artifacts")]
        assert symbols == ["AAPL"]
