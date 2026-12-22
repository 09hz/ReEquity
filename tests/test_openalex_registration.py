"""OpenAlex is a known, classified, declared source -- and nothing more yet.

bd ReEquity-6bk.1. Registration only: the fetch adapter and every HTTP call
belong to bd ReEquity-6bk.2, so nothing here touches the network.

It doubles as the acceptance test for the source contract from bd
ReEquity-liz.10: a new source should need one catalog descriptor, one policy
classification, and one diagnostics spec.
"""
from __future__ import annotations

import pytest

from services.ai.tool_router.research_plan import _official_auto_fetch
from services.ai.tool_router.source_policy import (
    OFFICIAL_AUTHORITATIVE_SOURCES,
    classify_source,
)
from services.ai.tool_router.tool_registry import (
    available_auto_fetch_sources,
    get_tool_registry_diagnostics,
)
from services.research.http_identity import DEFAULT_USER_AGENT
from services.research.search_links import build_source_search_links
from services.research.source_relevance import route_sources_for_query
from services.research.sources import all_sources, get, selector_options


def _openalex_tool():
    tools = [t for t in get_tool_registry_diagnostics().tools if t.source_family == "OpenAlex"]
    assert len(tools) == 1, tools
    return tools[0]


class TestCatalogEntry:
    def test_the_catalog_owns_openalex(self):
        descriptor = get("openalex")
        assert descriptor is not None
        assert descriptor.key == "openalex"
        assert descriptor.display_name == "OpenAlex"
        assert descriptor.requires_key is False

    def test_the_display_name_resolves_to_the_same_descriptor(self):
        assert get("OpenAlex") is get("openalex")

    def test_it_is_offered_once_it_can_fetch_but_never_preselected(self):
        # Changed deliberately by bd ReEquity-6bk.2: this test asserted the
        # source was hidden *because* it had no adapter yet. It has one now, so
        # the newsroom offers it -- but only ever on explicit request.
        assert "openalex" in {option["value"] for option in selector_options()}
        assert get("openalex").selected_by_default is False

    def test_default_routing_does_not_send_queries_to_it(self):
        routed = {route.source_id for route in route_sources_for_query("inflation", include_skipped=False)}
        assert "openalex" not in routed
        assert all(link.source != "OpenAlex" for link in build_source_search_links("inflation"))

    def test_an_explicit_request_yields_no_link_and_no_skip(self):
        # Changed deliberately by bd ReEquity-6bk.2: an explicit request used to
        # report "no fetch adapter yet". OpenAlex is now fetch-only: it has no
        # page to link to, so link building yields nothing and the Newsroom
        # fetch supplies its evidence (tests/test_openalex_reaches_the_research_analyst.py).
        assert build_source_search_links("inflation", ["openalex"]) == []


class TestPolicyClassification:
    @pytest.mark.parametrize("spelling", ["OpenAlex", "openalex", "OPENALEX", " openalex "])
    def test_every_spelling_is_context_only(self, spelling):
        decision = classify_source(spelling)
        assert decision.source_name == "OpenAlex"
        assert decision.source_quality == "third_party_context_only"
        assert decision.allowed is True
        assert decision.can_supply_numeric_facts is False
        assert decision.can_override_official is False

    def test_it_is_not_official_authoritative(self):
        assert "OpenAlex" not in OFFICIAL_AUTHORITATIVE_SOURCES

    @pytest.mark.parametrize("descriptor", all_sources(), ids=lambda d: d.key)
    def test_canonical_key_and_label_classify_identically(self, descriptor):
        """The case trap: "sec" used to lose the numeric authority "SEC" has."""
        label = descriptor.selector_label or descriptor.display_name
        by_key = classify_source(descriptor.key)
        by_label = classify_source(label)
        assert by_key == by_label

    @pytest.mark.parametrize(
        "key",
        ["fred", "sec", "bls", "bea", "fed", "treasury", "imf", "worldbank"],
    )
    def test_official_catalog_keys_keep_numeric_authority(self, key):
        decision = classify_source(key)
        assert decision.source_quality == "official_authoritative"
        assert decision.can_supply_numeric_facts is True

    @pytest.mark.parametrize(
        ("name", "expected"),
        [
            ("SEC", "SEC"),
            ("SEC EDGAR", "SEC"),
            ("Federal Reserve", "Federal Reserve"),
            ("Treasury", "Treasury"),
            ("World Bank", "World Bank"),
            ("Census", "Census"),
            ("Reuters", "Reuters"),
        ],
    )
    def test_display_names_used_by_live_callers_are_unchanged(self, name, expected):
        assert classify_source(name).source_name == expected


class TestDiagnosticsSpec:
    def test_it_appears_in_diagnostics_as_a_keyless_tool(self):
        tool = _openalex_tool()
        assert tool.env_var is None
        assert tool.enabled is True
        assert tool.official is False

    def test_it_is_never_auto_fetched(self):
        assert _openalex_tool().auto_fetch_allowed is False
        assert "OpenAlex" not in available_auto_fetch_sources()
        assert _official_auto_fetch("OpenAlex") is False

    def test_its_family_classifies_through_the_policy(self):
        assert classify_source(_openalex_tool().source_family).source_quality == "third_party_context_only"

    def test_the_polite_pool_contact_is_declared_through_the_shared_identity(self):
        tool = _openalex_tool()
        assert "REEQUITY_USER_AGENT" in tool.config_hint
        assert "mailto:" in tool.config_hint
        # The owner's decision stands: the default identity publishes no email.
        assert "@" not in DEFAULT_USER_AGENT

    def test_it_is_listed_in_the_markdown_report(self):
        assert "- OpenAlex works: enabled" in get_tool_registry_diagnostics().to_markdown()
