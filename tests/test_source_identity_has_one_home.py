from __future__ import annotations

import re
from pathlib import Path

from services.research.search_links import ResearchLink, build_source_search_links
from services.research.query_planner import plan_query
from services.research.source_relevance import normalize_source_id
from services.research.sources import (
    SourceDescriptor,
    get,
    register,
    selector_options,
)
from services.research.sources import catalog


SOURCE_KEYS = frozenset({
    "fred", "sec", "bls", "bea", "fed", "treasury", "imf",
    "worldbank", "wef", "news", "federal_reserve", "sec_edgar",
    "world_bank", "federalreserve", "frb", "edgar", "google",
    "google_news", "general_news", "treasury_fiscal_data",
    "fiscal_data", "fiscaldata",
})

# This allowlist may only ever SHRINK.
ALLOWLIST = frozenset({
    "services/research/sources/catalog.py",
    "services/research/evidence_packet.py",
    "services/research/evidence_coverage.py",
    "services/ai/tool_router/legacy_bridge.py",
    "scripts/clean_sec_newsroom_brief_pipeline.py",
})

KEY_LITERAL = re.compile(r"""(['"])([A-Za-z_][A-Za-z0-9_]*)\1""")
LIVE_ROOT = Path(__file__).resolve().parents[1] / "Live"


def _source_key_files() -> dict[str, set[str]]:
    files: dict[str, set[str]] = {}
    for path in LIVE_ROOT.rglob("*.py"):
        relative = path.relative_to(LIVE_ROOT).as_posix()
        if relative.startswith("tests/"):
            continue
        contents = path.read_text(encoding="utf-8")
        keys = {match.group(2) for match in KEY_LITERAL.finditer(contents)} & SOURCE_KEYS
        if keys:
            files[relative] = keys
    return files


def test_source_key_literals_have_one_catalog_owner() -> None:
    files = _source_key_files()
    enumerations = {
        path: sorted(keys)
        for path, keys in files.items()
        if len(keys) >= 4 and path not in ALLOWLIST
    }
    assert not enumerations, (
        "Files outside the source catalog enumerate four or more distinct "
        f"source keys: {enumerations}"
    )


def test_registered_descriptor_drives_selector_and_search(monkeypatch) -> None:
    monkeypatch.setattr(catalog, "_SOURCES", dict(catalog._SOURCES))
    synthetic = SourceDescriptor(
        key="synthetic_feed",
        display_name="Synthetic Feed",
        category="news",
        homepage_url="https://example.test/",
        description="A synthetic source used to verify catalog integration.",
        ai_use="Test-only source.",
        link_builder=lambda planned, relevance, reason: [
            ResearchLink("Synthetic result", "Synthetic Feed", "https://example.test/search")
        ],
        selector_label="Synthetic Feed",
    )

    register(synthetic)

    assert get("synthetic_feed") is synthetic
    assert {"label": "Synthetic Feed", "value": "synthetic_feed"} in selector_options()
    links = build_source_search_links("market outlook", ["synthetic_feed"])
    assert [(link.title, link.url) for link in links] == [
        ("Synthetic result", "https://example.test/search")
    ]


def test_all_existing_source_aliases_resolve_to_short_keys() -> None:
    expected = {
        "federalreserve": "fed",
        "frb": "fed",
        "federal_reserve": "fed",
        "edgar": "sec",
        "sec_edgar": "sec",
        "google": "news",
        "google_news": "news",
        "general_news": "news",
        "world_bank": "worldbank",
        "treasury_fiscal_data": "treasury",
        "fiscal_data": "treasury",
        "fiscaldata": "treasury",
    }
    assert {alias: normalize_source_id(alias) for alias in expected} == expected


def test_query_planner_emits_only_canonical_source_keys() -> None:
    planned = plan_query("inflation and SEC earnings")
    assert planned.source_hints == ("fred", "bls", "bea", "fed", "sec")
    selected_aliases = plan_query(
        "market outlook",
        selected_sources=["federal_reserve", "sec_edgar"],
    )
    assert selected_aliases.source_hints == ("fed", "sec")


def test_treasury_link_builder_omits_non_fiscal_queries() -> None:
    treasury = get("treasury")
    assert treasury is not None
    assert treasury.link_builder(plan_query("market outlook"), "low", "irrelevant") == []


def test_bls_inflation_links_include_cpi_topic_page() -> None:
    links = build_source_search_links("inflation", ["bls"])
    assert links[0].title == "BLS CPI topic page"
    assert links[0].url == "https://www.bls.gov/cpi/"


def test_sec_uses_company_search_when_ticker_is_present() -> None:
    links = build_source_search_links("MSFT filings", ["sec"])
    assert len(links) == 1
    assert "entityName=MSFT" in links[0].url
    assert links[0].metadata["ticker"] == "MSFT"
