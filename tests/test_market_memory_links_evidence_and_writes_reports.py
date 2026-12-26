"""Market memory turns ingested text into linked evidence, entities and reports.

Ported from the hand-run ``market_memory/self_test.py`` (bd ReEquity-37j.7). Its
first half already used a temporary store. Its second half ingested artifacts
from, and wrote reports into, the real ``Live/data/market_memory`` store. Here
that half runs against a ``tmp_path`` live root.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from services.ai.market_memory.ingest import (
    ingest_latest_artifacts,
    ingest_text_packet,
    seed_sample_memory,
)
from services.ai.market_memory.reports import build_snapshot, write_memory_reports
from services.ai.market_memory.storage import MarketMemoryStore

REPORT_KEYS = (
    "snapshot_path",
    "market_report_path",
    "entity_report_path",
    "relationship_report_path",
    "hypothesis_report_path",
)


@pytest.fixture
def store(tmp_path):
    return MarketMemoryStore(tmp_path / "market_memory.sqlite", tmp_path / "ledger.jsonl")


def test_ingested_text_becomes_evidence_entities_and_relationships(store):
    sample = seed_sample_memory(store)
    assert sample.get("evidence_id")

    ingest_text_packet(
        store=store,
        source_type="manual_test",
        source_path="manual://market_memory_test",
        title="Market memory test",
        text=(
            "AMD, NVDA, TSM and ASML are linked to semiconductors and AI infrastructure. "
            "Walk-forward validation should reject overfit strategy ideas before user handoff."
        ),
        metadata={
            "symbols": ["AMD", "NVDA", "TSM", "ASML"],
            "themes": ["AI infrastructure", "Semiconductors"],
        },
    )

    counts = store.summary_counts()
    assert counts["evidence_items"] >= 2
    assert counts["entities"] >= 4
    assert counts["relationships"] >= 4
    assert build_snapshot(store).get("top_relationships")


def test_reports_are_written_under_the_given_live_root(tmp_path):
    live_root = tmp_path / "Live"
    ingest_latest_artifacts(live_root, limit=10, seed_sample=True)

    reports = write_memory_reports(live_root)

    for key in REPORT_KEYS:
        path = Path(reports[key])
        assert path.exists() and path.stat().st_size > 0, key
        assert live_root in path.parents, key
    market_report = Path(reports["market_report_path"]).read_text(encoding="utf-8")
    assert "Market Memory Report" in market_report
