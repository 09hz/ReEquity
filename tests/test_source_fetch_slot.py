"""A source descriptor can supply evidence, links, or both -- never a fake of either.

bd ReEquity-c3s. SourceDescriptor had a mandatory link_builder and no slot for
"given a query, return evidence", so a fetching source (OpenAlex, bd
ReEquity-6bk.2) would have had to register its fetch outside the catalog and
recreate the parallel registry ReEquity-liz.10 removed.

Everything here is synthetic and offline. No test registers a real fetching
source and nothing touches the network.
"""

from __future__ import annotations

import dataclasses
import subprocess
import sys
from pathlib import Path

import pytest

from services.ai.tool_router.evidence_schema import EvidencePacket, EvidenceRow
from services.research import evidence_packet as research_evidence_packet
from services.research.query_planner import plan_query
from services.research.search_links import build_source_search_links
from services.research.sources import catalog
from services.research.sources.descriptor import SourceDescriptor


FETCHER_KEY = "fetchprobe"
LINKER_KEY = "linkprobe"

# The eleven sources registered when this slot was added. A subset check, so
# registering a twelfth source does not require editing this test.
EXISTING_KEYS = frozenset({
    "fred", "sec", "bls", "bea", "fed", "treasury",
    "imf", "worldbank", "wef", "news", "openalex",
})


def _fake_fetch(planned):
    return EvidencePacket(
        question=planned.original,
        rows=[
            EvidenceRow(
                source_family="Fetch Probe",
                source_quality="third_party_context_only",
                evidence_type="synthetic",
                title=f"Synthetic evidence for {planned.normalized}",
                url="https://example.invalid/evidence/1",
            )
        ],
    )


def _fake_links(planned, relevance, reason):
    from services.research.search_links import ResearchLink

    return [ResearchLink("Link Probe result", "Link Probe", "https://example.invalid/search")]


def _descriptor(key: str, **overrides) -> SourceDescriptor:
    fields = dict(
        key=key,
        display_name=key.title(),
        category="test",
        homepage_url="https://example.invalid/",
        description="Synthetic source for the fetch-slot tests.",
        ai_use="Test-only source.",
    )
    fields.update(overrides)
    return SourceDescriptor(**fields)


@pytest.fixture
def registered_probes():
    """Register one fetch-only and one link-only source, then restore the catalog.

    catalog.register mutates module-level state; without the restore these
    leak into every later test in the process.
    """
    original = dict(catalog._SOURCES)
    catalog.register(_descriptor(FETCHER_KEY, fetch=_fake_fetch))
    catalog.register(_descriptor(LINKER_KEY, link_builder=_fake_links))
    try:
        yield
    finally:
        catalog._SOURCES.clear()
        catalog._SOURCES.update(original)


def test_the_catalog_starts_without_the_probes():
    assert catalog.get(FETCHER_KEY) is None
    assert catalog.get(LINKER_KEY) is None


# --- the slot itself --------------------------------------------------------

def test_a_descriptor_without_a_fetch_cannot_supply_evidence():
    source = _descriptor(LINKER_KEY, link_builder=_fake_links)
    assert source.fetch is None
    assert source.can_supply_evidence is False


def test_a_descriptor_with_a_fetch_can_supply_evidence():
    source = _descriptor(FETCHER_KEY, fetch=_fake_fetch)
    assert source.can_supply_evidence is True


def test_fetch_returns_the_router_evidence_packet():
    source = _descriptor(FETCHER_KEY, fetch=_fake_fetch)
    packet = source.fetch(plan_query("inflation outlook"))

    assert isinstance(packet, EvidencePacket)
    assert packet.question == "inflation outlook"
    assert [type(row) for row in packet.rows] == [EvidenceRow]
    # The router's model, not the research-side class of the same name (hvq).
    assert not isinstance(packet, research_evidence_packet.EvidencePacket)


def test_a_fetch_only_source_needs_no_link_builder():
    source = _descriptor(FETCHER_KEY, fetch=_fake_fetch)
    assert source.link_builder is None


# --- the catalog question ---------------------------------------------------

def test_the_catalog_answers_which_sources_can_supply_evidence(registered_probes):
    keys = {source.key for source in catalog.evidence_sources()}
    assert FETCHER_KEY in keys
    assert LINKER_KEY not in keys


def test_evidence_sources_are_exactly_the_registered_sources_with_a_fetch(registered_probes):
    expected = [source for source in catalog.all_sources() if source.fetch is not None]
    assert catalog.evidence_sources() == expected


# --- link-only regression ---------------------------------------------------

def test_a_link_only_source_still_builds_links(registered_probes):
    links = build_source_search_links("inflation outlook", [LINKER_KEY])
    assert [(link.title, link.url) for link in links] == [
        ("Link Probe result", "https://example.invalid/search")
    ]


def test_a_fetch_only_source_yields_no_links_and_no_fallback(registered_probes):
    """A known source with no link page must not crash link building, and must
    not be mistaken for an unknown source and handed a Google fallback."""
    links = build_source_search_links("inflation outlook", [FETCHER_KEY])
    assert links == []


# --- OpenAlex ---------------------------------------------------------------

def test_openalex_has_no_fake_link_builder():
    openalex = catalog.get("openalex")
    assert openalex is not None
    assert openalex.link_builder is None


# --- construction validity --------------------------------------------------

def test_every_existing_catalog_source_still_constructs():
    by_key = {source.key: source for source in catalog.all_sources()}
    assert EXISTING_KEYS <= set(by_key)
    for key in EXISTING_KEYS:
        rebuilt = dataclasses.replace(by_key[key])
        assert rebuilt == by_key[key]


def test_an_offered_source_that_can_do_nothing_is_rejected():
    with pytest.raises(ValueError, match="neither a link_builder nor a fetch"):
        _descriptor("inert", enabled_by_default=True)


def test_a_preselected_source_that_can_do_nothing_is_rejected():
    with pytest.raises(ValueError, match="neither a link_builder nor a fetch"):
        _descriptor("inert", enabled_by_default=False, selected_by_default=True)


def test_a_hidden_source_may_wait_for_its_adapter():
    """Registered for identity, policy and diagnostics only -- OpenAlex's shape
    until bd ReEquity-6bk.2. Rejecting it would force a fake back in."""
    source = _descriptor("pending", enabled_by_default=False)
    assert source.link_builder is None
    assert source.fetch is None
    assert source.can_supply_evidence is False


# --- import direction -------------------------------------------------------

def test_the_descriptor_does_not_import_the_ai_package_at_runtime():
    """services.ai.tool_router.source_policy imports services.research.sources,
    so a runtime import of the router schema from the descriptor is a cycle.
    The schema is named under TYPE_CHECKING only; this keeps it that way."""
    live = Path(__file__).resolve().parents[1] / "Live"
    probe = (
        "import sys; "
        "import services.research.sources.descriptor; "
        "leaked = sorted(m for m in sys.modules if m == 'services.ai' or m.startswith('services.ai.')); "
        "print(leaked); "
        "sys.exit(1 if leaked else 0)"
    )
    result = subprocess.run(
        [sys.executable, "-c", probe],
        cwd=live,
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert result.returncode == 0, result.stdout + result.stderr


# --- fixture hygiene --------------------------------------------------------

def test_the_fixture_left_the_catalog_as_it_found_it():
    """Defined LAST on purpose. pytest runs a module in definition order, so by
    the time this executes the probe-registering tests above have all run. The
    matching check at the top of the file asserts the starting state and cannot
    see a leak; this one can. catalog.register mutates module-level state, so a
    leak here would contaminate every later test module in the process.
    """
    assert catalog.get(FETCHER_KEY) is None
    assert catalog.get(LINKER_KEY) is None
