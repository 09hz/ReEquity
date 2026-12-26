"""Every catalog source classifies the same through every name it goes by.

bd ReEquity-oqq. Source identity used to have four normalizers and two
vocabularies: lowercase keys ("sec") in the catalog and display-cased names
("SEC", "Federal Reserve") in the tool router's policy sets. classify_source was
keyed on the display names, so a source named by its canonical key could
silently lose the right to supply numbers, and a source registered in the
catalog was never classified at all.

Policy is now derived from the descriptor: its name is the descriptor's
``policy_label`` and its tier follows from its ``authority``. These tests pin
the classification of EVERY catalog source, reached through every entry point
that used to resolve source identity on its own, so behaviour preservation is
measured rather than assumed. A source added to the catalog without a row in
EXPECTED fails here on purpose: decide its tier, then add the row.
"""
from __future__ import annotations

import pytest

from services.ai.tool_router.research_plan import build_research_plan
from services.ai.tool_router.source_policy import classify_source, source_policy_snapshot
from services.ai.tool_router.tool_registry import get_tool_registry_diagnostics
from services.research.source_relevance import normalize_source_id
from services.research.sources import all_sources, catalog


OFFICIAL = "official_authoritative"
THIRD_PARTY = "third_party_context_only"
UNCLASSIFIED = "unclassified_context_only"

# key -> (policy name, tier). The tiers are what classify_source returned for
# each source's label before bd ReEquity-oqq, with one deliberate exception:
# "news" was unclassified only because its label "General Economic News" was in
# no hand-kept set; its descriptor says AGGREGATOR, which is third-party context
# (same permissions: allowed, no override, no numbers).
EXPECTED = {
    "fred": ("FRED", OFFICIAL),
    "sec": ("SEC", OFFICIAL),
    "bls": ("BLS", OFFICIAL),
    "bea": ("BEA", OFFICIAL),
    "fed": ("Federal Reserve", OFFICIAL),
    "treasury": ("Treasury", OFFICIAL),
    "imf": ("IMF", OFFICIAL),
    "worldbank": ("World Bank", OFFICIAL),
    "wef": ("WEF", UNCLASSIFIED),
    "news": ("General Economic News", THIRD_PARTY),
    "openalex": ("OpenAlex", THIRD_PARTY),
}


def _names(source) -> list[str]:
    return [
        name
        for name in (
            source.key,
            source.display_name,
            source.selector_label,
            source.route_name,
            source.policy_name,
            *source.aliases,
        )
        if name
    ]


def _spellings(name: str) -> list[str]:
    return [name, name.lower(), name.upper(), f"  {name}  "]


def test_every_catalog_source_has_a_pinned_classification():
    assert {source.key for source in all_sources()} == set(EXPECTED)


@pytest.mark.parametrize("source", all_sources(), ids=lambda s: s.key)
def test_every_name_a_source_goes_by_classifies_identically(source):
    expected_name, expected_tier = EXPECTED[source.key]
    for name in _names(source):
        for spelling in _spellings(name):
            decision = classify_source(spelling)
            assert (decision.source_name, decision.source_quality) == (expected_name, expected_tier), spelling


@pytest.mark.parametrize("source", all_sources(), ids=lambda s: s.key)
def test_every_name_a_source_goes_by_normalizes_to_its_key(source):
    for name in _names(source):
        for spelling in _spellings(name):
            assert catalog.normalize(spelling) == source.key, spelling
            assert normalize_source_id(spelling) == source.key, spelling


@pytest.mark.parametrize("key", [k for k, (_, tier) in EXPECTED.items() if tier == OFFICIAL])
def test_official_sources_may_supply_and_override_numbers(key):
    decision = classify_source(key)
    assert decision.allowed and decision.can_supply_numeric_facts and decision.can_override_official


@pytest.mark.parametrize("key", [k for k, (_, tier) in EXPECTED.items() if tier != OFFICIAL])
def test_context_sources_may_never_supply_numbers(key):
    decision = classify_source(key)
    assert decision.allowed
    assert not decision.can_supply_numeric_facts
    assert not decision.can_override_official


@pytest.mark.parametrize(
    ("spelling", "expected"),
    [
        # The alias map normalize_source_name kept before oqq; these spellings
        # now live as descriptor aliases and must classify as they did.
        ("sec edgar", ("SEC", OFFICIAL)),
        ("sec companyfacts", ("SEC", OFFICIAL)),
        ("SEC EDGAR companyfacts", ("SEC", OFFICIAL)),
        ("federal reserve economic data", ("FRED", OFFICIAL)),
        ("st louis fed", ("FRED", OFFICIAL)),
        ("bureau of labor statistics", ("BLS", OFFICIAL)),
        ("Bureau of Economic Analysis", ("BEA", OFFICIAL)),
        ("bea.gov", ("BEA", OFFICIAL)),
        ("federal reserve", ("Federal Reserve", OFFICIAL)),
        ("US Treasury", ("Treasury", OFFICIAL)),
        ("world bank", ("World Bank", OFFICIAL)),
        # The case trap: a descriptor's full display name used to fall through
        # to unclassified and lose numeric authority.
        ("U.S. Bureau of Labor Statistics", ("BLS", OFFICIAL)),
        ("FRED / Federal Reserve Bank of St. Louis", ("FRED", OFFICIAL)),
        ("International Monetary Fund", ("IMF", OFFICIAL)),
    ],
)
def test_legacy_spellings_of_catalog_sources(spelling, expected):
    decision = classify_source(spelling)
    assert (decision.source_name, decision.source_quality) == expected


@pytest.mark.parametrize(
    ("spelling", "expected"),
    [
        # Names the catalog does not own keep their exact pre-oqq answers,
        # case-sensitivity included.
        ("Census", ("Census", OFFICIAL)),
        ("census", ("Census", OFFICIAL)),
        ("company_sec_filing", ("company_sec_filing", "company_official")),
        ("Reuters", ("Reuters", THIRD_PARTY)),
        ("reuters", ("reuters", UNCLASSIFIED)),
        ("newsapi", ("news_api", THIRD_PARTY)),
        ("market_news", ("market_news", THIRD_PARTY)),
        ("forum", ("forum", "blocked_or_low_trust")),
        ("unknown", ("unknown", "blocked_or_low_trust")),
        ("", ("unknown", "blocked_or_low_trust")),
        (None, ("unknown", "blocked_or_low_trust")),
        ("third_party_news", ("third_party_news", UNCLASSIFIED)),
        ("Some Blog", ("Some Blog", UNCLASSIFIED)),
    ],
)
def test_names_outside_the_catalog(spelling, expected):
    decision = classify_source(spelling)
    assert (decision.source_name, decision.source_quality) == expected


def test_every_family_the_research_plan_names_is_a_catalog_source():
    plan = build_research_plan(
        "AMD revenue, CPI, payrolls, GDP growth and fed rates, plus news headlines"
    )
    families = {step.source_family for step in plan.steps} - {"third_party_news"}
    assert families == {"SEC", "FRED", "BLS", "BEA", "Federal Reserve"}
    for family in families:
        descriptor = catalog.get(family)
        assert descriptor is not None and descriptor.policy_label == family


def test_every_diagnostics_family_matches_its_catalog_classification():
    catalog_tools = [t for t in get_tool_registry_diagnostics().tools if catalog.get(t.source_family)]
    assert {t.source_family for t in catalog_tools} == {"SEC", "FRED", "BLS", "BEA", "OpenAlex"}
    for tool in catalog_tools:
        assert tool.official == (classify_source(tool.source_family).source_quality == OFFICIAL)


def test_the_policy_snapshot_lists_catalog_sources_by_tier():
    snapshot = source_policy_snapshot()
    assert snapshot["official_authoritative"] == sorted(
        ["BEA", "BLS", "Census", "FRED", "Federal Reserve", "IMF", "SEC", "Treasury", "World Bank"]
    )
    assert snapshot["third_party_context_only"] == sorted(
        ["AP", "Bloomberg", "CNBC", "General Economic News", "OpenAlex", "Reuters", "WSJ",
         "analyst_article", "market_news", "news_api"]
    )
