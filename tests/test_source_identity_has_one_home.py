from __future__ import annotations

import re
from pathlib import Path

import pytest

from services.ai.tool_router.source_policy import OFFICIAL_AUTHORITATIVE_SOURCES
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


# This allowlist may only ever SHRINK.
ALLOWLIST = frozenset({
    "services/research/sources/catalog.py",
    "services/research/evidence_packet.py",
    "services/research/evidence_coverage.py",
    "services/ai/tool_router/legacy_bridge.py",
    "scripts/clean_sec_newsroom_brief_pipeline.py",
})

LIVE_ROOT = Path(__file__).resolve().parents[1] / "Live"


def _source_keys() -> frozenset[str]:
    """Every registered key and alias, read from the catalog at call time."""
    return frozenset(
        name
        for source in catalog.all_sources()
        for name in (source.key, *source.aliases)
    )


def _display_names() -> frozenset[str]:
    """The display-cased spellings, read from the two places that own them.

    The catalog supplies labels and upper-cased keys. The tool router's policy
    set is a second vocabulary (it alone knows "Census") until bd ReEquity-oqq
    consolidates the two.
    """
    names = set(OFFICIAL_AUTHORITATIVE_SOURCES)
    for source in catalog.all_sources():
        names.update((source.key.upper(), source.display_name))
        names.update(filter(None, (source.selector_label, source.route_name)))
    return frozenset(names)


def _files_naming(
    vocabulary: frozenset[str], root: Path = LIVE_ROOT
) -> dict[str, set[str]]:
    """Files under ``root`` holding a whole string literal from ``vocabulary``."""
    alternatives = "|".join(map(re.escape, sorted(vocabulary)))
    literal = re.compile(rf"""(['"])({alternatives})\1""")
    files: dict[str, set[str]] = {}
    for path in root.rglob("*.py"):
        relative = path.relative_to(root).as_posix()
        if relative.startswith("tests/"):
            continue
        contents = path.read_text(encoding="utf-8")
        names = {match.group(2) for match in literal.finditer(contents)}
        if names:
            files[relative] = names
    return files


def _enumerations(
    vocabulary: frozenset[str], root: Path = LIVE_ROOT
) -> dict[str, list[str]]:
    return {
        path: sorted(names)
        for path, names in _files_naming(vocabulary, root).items()
        if len(names) >= 4 and path not in ALLOWLIST
    }


def test_source_key_literals_have_one_catalog_owner() -> None:
    enumerations = _enumerations(_source_keys())
    assert not enumerations, (
        "Files outside the source catalog enumerate four or more distinct "
        f"source keys: {enumerations}"
    )


def test_newly_registered_source_is_guarded(monkeypatch, tmp_path) -> None:
    monkeypatch.setattr(catalog, "_SOURCES", dict(catalog._SOURCES))
    added = {"tomorrow_feed", "tomorrow_alias"}
    assert not added & _source_keys()

    register(SourceDescriptor(
        key="tomorrow_feed",
        display_name="Tomorrow Feed",
        category="news",
        homepage_url="https://example.test/",
        description="A source registered after the guard was written.",
        ai_use="Test-only source.",
        aliases=("tomorrow_alias",),
        enabled_by_default=False,
    ))
    (tmp_path / "second_list.py").write_text(
        'NAMES = ["tomorrow_feed", "tomorrow_alias", "openalex", "fred"]\n',
        encoding="utf-8",
    )

    assert added <= _source_keys()
    assert _enumerations(_source_keys(), tmp_path) == {
        "second_list.py": ["fred", "openalex", "tomorrow_alias", "tomorrow_feed"]
    }


@pytest.mark.xfail(
    strict=True,
    raises=AssertionError,
    reason=(
        "bd ReEquity-oqq owns consolidating the display-cased source vocabulary; "
        "run with --runxfail to list the files"
    ),
)
def test_display_cased_source_names_have_one_home() -> None:
    enumerations = _enumerations(_display_names())
    assert not enumerations, (
        "Files outside the allowlist enumerate four or more distinct "
        f"display-cased source names: {enumerations}"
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
