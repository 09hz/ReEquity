"""A newly registered source must reach its consumers from the catalog alone.

This is the behavioural counterpart to tests/test_source_identity_has_one_home.py.
That test scans the tree for source-key literals, which catches a NEW duplicate
vocabulary appearing. It cannot tell you whether the single vocabulary actually
WORKS -- a catalog that every consumer ignores would pass it cleanly.

So this test registers a synthetic source and asserts it arrives, with no edit
anywhere outside the catalog. That is the contract ReEquity-liz.10 was closed
on, and the question ReEquity-6bk.1 (register OpenAlex) was the acceptance test
for.

The policy layer and the tool-router diagnostics used to be the two consumers
that were NOT catalog-driven (bd ReEquity-oqq): classify_source fell through to
unclassified_context_only and every diagnostics entry was hand-written. Both
now read the descriptor, and the last two tests below assert it.
"""

from __future__ import annotations

from dataclasses import replace

import pytest

from services.ai.tool_router.source_policy import classify_source
from services.ai.tool_router.tool_registry import get_tool_registry_diagnostics
from services.research.search_links import build_source_search_links
from services.research.source_registry import build_default_source_registry
from services.research.source_relevance import normalize_source_id
from services.research.sources import catalog
from services.research.sources.descriptor import DiagnosticsSpec, SourceAuthority, SourceDescriptor


PROBE_KEY = "contractprobe"


@pytest.fixture
def registered_probe():
    """Register a synthetic source, then put the catalog back exactly as found.

    catalog.register mutates module-level state, so without the restore this
    source leaks into every test that runs afterwards in the same process.
    """
    original = dict(catalog._SOURCES)
    catalog.register(
        SourceDescriptor(
            key=PROBE_KEY,
            display_name="Contract Probe",
            category="academic",
            homepage_url="https://example.invalid/",
            description="Synthetic source used only to prove the contract holds.",
            ai_use="Never used for real research; exists for this test.",
            link_builder=lambda planned, relevance, reason: [
                {"label": "Contract Probe", "url": "https://example.invalid/?q=x"}
            ],
            aliases=("contract_probe", "Contract-Probe"),
            requires_key=False,
            enabled_by_default=True,
            priority=99,
            selector_label="Contract Probe",
        )
    )
    try:
        yield
    finally:
        catalog._SOURCES.clear()
        catalog._SOURCES.update(original)


def test_the_fixture_leaves_the_catalog_as_it_found_it():
    """Guards the fixture itself, so a leak shows up here and not as a baffling
    failure in an unrelated test later in the run."""
    assert catalog.get(PROBE_KEY) is None


def test_it_appears_in_the_newsroom_selector(registered_probe):
    values = [option["value"] for option in catalog.selector_options()]
    assert PROBE_KEY in values


def test_its_aliases_resolve_through_the_catalog(registered_probe):
    assert catalog.normalize("contract_probe") == PROBE_KEY
    assert catalog.normalize("Contract-Probe") == PROBE_KEY


def test_its_aliases_resolve_through_the_relevance_normalizer(registered_probe):
    """A second normalizer lives in source_relevance.py. It must agree with the
    catalog rather than keep its own alias map."""
    assert normalize_source_id("contract_probe") == PROBE_KEY


def test_search_link_building_routes_it(registered_probe):
    links = build_source_search_links("inflation outlook", [PROBE_KEY])
    rendered = str(links)
    assert "example.invalid" in rendered, (
        "a registered source produced no search links, so link building is not "
        "reading the catalog"
    )


def test_the_trusted_source_registry_view_includes_it(registered_probe):
    """ResearchSource is a VIEW projected from SourceDescriptor since liz.10.
    If this fails, it has grown back into an independent second table."""
    registry = build_default_source_registry()
    keys = {
        getattr(source, "key", getattr(source, "source_id", None))
        for source in registry.all(enabled_only=False)
    }
    assert PROBE_KEY in keys


def test_the_policy_layer_classifies_it_by_every_name(registered_probe):
    """Its tier comes from the descriptor's authority, whichever name it is
    asked by -- the key, an alias or the display name."""
    catalog.register(replace(catalog.get(PROBE_KEY), authority=SourceAuthority.PRIMARY))
    for name in (PROBE_KEY, "contract_probe", "Contract-Probe", "Contract Probe", "CONTRACTPROBE"):
        decision = classify_source(name)
        assert decision.source_name == "Contract Probe", name
        assert decision.source_quality == "official_authoritative", name
        assert decision.can_supply_numeric_facts is True, name


def test_it_appears_in_the_tool_router_diagnostics(registered_probe):
    catalog.register(replace(
        catalog.get(PROBE_KEY),
        authority=SourceAuthority.PRIMARY,
        diagnostics=DiagnosticsSpec("Contract Probe data", auto_fetch_allowed=True),
    ))
    tools = [t for t in get_tool_registry_diagnostics().tools if t.name == "Contract Probe data"]
    assert len(tools) == 1
    assert tools[0].source_family == "Contract Probe"
    assert tools[0].official is True
    assert tools[0].auto_fetch_allowed is True
