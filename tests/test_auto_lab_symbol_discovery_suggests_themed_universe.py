"""AI Symbol Discovery suggests a themed universe and can page past it.

Discovery is offline (a static theme map), so these run without network.
Reports are written under a ``tmp_path`` live_root.
"""

from __future__ import annotations

from pathlib import Path

import pytest
from dash.development.base_component import Component

from services.ai.auto_lab_orchestrator.symbol_discovery import discover_symbol_universe
from services.ai.auto_lab_orchestrator.symbol_discovery_reporter import (
    render_symbol_discovery_markdown,
    write_symbol_discovery_reports,
)

DISCOVERY_UI_IDS = {
    "main-autolab-symbols",
    "main-autolab-discovery-theme",
    "main-autolab-discovery-max-symbols",
    "main-autolab-suggest-symbols",
    "main-autolab-discovery-report",
    "main-autolab-discovery-paths",
    "main-autolab-discovery-store",
}

CROWDED_SEEDS = {"AMD", "NVDA", "MSFT", "AAPL", "TSLA"}


@pytest.fixture(scope="module")
def semis_packet():
    return discover_symbol_universe("AMD", "semiconductors, AI infrastructure", 10)


def test_a_semiconductor_theme_suggests_the_seed_and_its_peers(semis_packet):
    symbols = semis_packet.get("suggested_symbols", [])
    assert {"AMD", "NVDA"} <= set(symbols), symbols


def test_a_mining_theme_is_recognised_and_suggests_miners():
    mining = discover_symbol_universe("AMD", "mining", 10)
    assert "mining" in mining["theme_hits"]
    assert {"FCX", "NEM", "GOLD", "XME"} & set(mining["suggested_symbols"])


def test_excluding_the_first_page_returns_a_different_page():
    first = discover_symbol_universe("AMD", "mining", 10)
    second = discover_symbol_universe(
        "AMD", "mining", 10, exclude_symbols=first["suggested_symbols"]
    )
    assert second["suggested_symbols"] != first["suggested_symbols"]


def test_seeds_survive_even_when_they_fill_the_page_and_paging_still_moves():
    seeds = ",".join(sorted(CROWDED_SEEDS))
    crowded = discover_symbol_universe(seeds, "mining", 5)
    assert CROWDED_SEEDS <= set(crowded["suggested_symbols"])
    crowded_next = discover_symbol_universe(
        seeds, "mining", 5, exclude_symbols=crowded["suggested_symbols"]
    )
    assert CROWDED_SEEDS <= set(crowded_next["suggested_symbols"])
    assert crowded_next["suggested_symbols"] != crowded["suggested_symbols"]


def test_the_markdown_report_has_its_title_and_universe_section(semis_packet):
    md = render_symbol_discovery_markdown(semis_packet)
    assert "AI Symbol Discovery Report" in md
    assert "Suggested universe" in md


def test_writing_reports_creates_every_artifact_under_live_root(semis_packet, tmp_path):
    live_root = tmp_path / "Live"
    paths = write_symbol_discovery_reports(live_root, semis_packet)
    for key in ("run_dir", "report_path", "json_path", "manifest_path"):
        assert paths.get(key), f"missing {key}: {paths}"
        path = Path(paths[key])
        assert path.exists(), f"{key} was not written: {path}"
        assert path.resolve().is_relative_to(live_root.resolve())


def test_the_auto_lab_tab_has_the_discovery_controls():
    from ui.auto_lab_ui import build_auto_lab_tab

    ids = set()
    stack = [build_auto_lab_tab()]
    while stack:
        item = stack.pop()
        if isinstance(item, (list, tuple)):
            stack.extend(item)
        elif isinstance(item, Component):
            if isinstance(getattr(item, "id", None), str):
                ids.add(item.id)
            stack.append(getattr(item, "children", None))
    assert DISCOVERY_UI_IDS <= ids, sorted(DISCOVERY_UI_IDS - ids)
