"""OpenAlex works reach the Research Analyst prompt, on explicit request only.

bd ReEquity-6bk.2. The adapter is a SourceDescriptor fetch returning
EvidenceRow, and the live caller is the Newsroom fetch (``_build_results``),
whose cards travel through the Dash brief store and the newsroom evidence
bridge into ResearchAnalystService.build_prompt. An adapter that nothing calls
would be the bars_adapter.py case (AGENTS.md rule 4), so the last test here
walks the whole live path.

No network: ``requests.get`` is replaced by a router that serves a real
OpenAlex response captured into tests/fixtures and refuses every other host.
"""
from __future__ import annotations

import json
from pathlib import Path

import pytest
import requests

from services.ai.research_analyst import ResearchAnalystService
from services.research import openalex_adapter
from services.research.evidence_row import EvidenceRow
from services.research.http_identity import research_user_agent
from services.research.newsroom_callbacks import _build_results
from services.research.newsroom_evidence_bridge import build_newsroom_evidence_packet
from services.research.query_planner import plan_query
from services.research.sources import default_selected_sources, get, selector_options

FIXTURE = Path(__file__).parent / "fixtures" / "openalex_works_inflation_persistence.json"
TOPIC = "inflation persistence"
FIRST_DOI = "10.2307/2118513"
FIRST_ABSTRACT_START = "This paper demonstrates"


class _Response:
    def __init__(self, payload):
        self._payload = payload
        self.status_code = 200

    def json(self):
        return self._payload

    def raise_for_status(self):
        return None


@pytest.fixture
def openalex_http(monkeypatch):
    """Serve the fixture for api.openalex.org; fail loudly for anything else."""
    calls: list[dict] = []
    payload = json.loads(FIXTURE.read_text())

    def fake_get(url, *args, **kwargs):
        if not str(url).startswith("https://api.openalex.org/"):
            raise AssertionError(f"unexpected outbound request in test: {url}")
        calls.append({"url": url, **kwargs})
        return _Response(payload)

    monkeypatch.setattr(requests, "get", fake_get)
    openalex_adapter._CACHE.clear()
    yield calls
    openalex_adapter._CACHE.clear()


def _rows():
    return openalex_adapter.fetch_openalex_works(plan_query(TOPIC, selected_sources=["openalex"]))


# --- the descriptor ---------------------------------------------------------

def test_the_catalog_descriptor_carries_the_fetch():
    descriptor = get("openalex")
    assert descriptor.fetch is openalex_adapter.fetch_openalex_works
    assert descriptor.can_supply_evidence
    assert descriptor.link_builder is None


def test_it_is_offered_but_never_preselected():
    assert "openalex" in {option["value"] for option in selector_options()}
    assert "openalex" not in default_selected_sources()


# --- the mapping ------------------------------------------------------------

def test_every_work_becomes_a_canonical_row(openalex_http):
    rows = _rows()
    assert len(rows) == 3
    assert all(isinstance(row, EvidenceRow) for row in rows)
    assert {row.source_family for row in rows} == {"OpenAlex"}
    assert {row.source_quality for row in rows} == {"third_party_context_only"}
    assert {row.evidence_type for row in rows} == {"scholarly_work"}


def test_the_doi_is_the_stable_identifier(openalex_http):
    first = _rows()[0]
    assert first.row_id == FIRST_DOI
    assert first.url == f"https://doi.org/{FIRST_DOI}"
    assert first.metadata["doi"] == FIRST_DOI
    assert first.metadata["openalex_id"] == "https://openalex.org/W4210365901"


def test_the_abstract_is_rebuilt_from_the_inverted_index(openalex_http):
    rows = _rows()
    assert rows[0].metadata["abstract"].startswith(FIRST_ABSTRACT_START)
    # works without an abstract carry an empty one, never the title
    assert rows[1].metadata["abstract"] == ""


def test_bibliographic_fields_are_kept(openalex_http):
    meta = _rows()[0].metadata
    assert meta["published_at"] == "1995-02-01"
    assert meta["publication_year"] == 1995
    assert meta["cited_by_count"] >= 1
    assert meta["authors"] and "Fuhrer" in meta["authors"][0]
    assert "is_oa" in meta


def test_it_never_emits_a_numeric_value(openalex_http):
    # mechanism evidence only: citation counts are metadata, not values
    assert all(row.values == {} for row in _rows())


# --- the request ------------------------------------------------------------

def test_the_request_uses_the_shared_identity_and_a_timeout(openalex_http):
    _rows()
    assert len(openalex_http) == 1
    call = openalex_http[0]
    assert call["url"].startswith("https://api.openalex.org/works")
    assert call["headers"]["User-Agent"] == research_user_agent()
    assert call.get("timeout")
    params = call.get("params") or {}
    assert "inflation" in str(params.get("search", "")).lower()


def test_a_repeated_query_is_served_from_the_cache(openalex_http):
    first = _rows()
    second = _rows()
    assert len(openalex_http) == 1
    assert [r.row_id for r in first] == [r.row_id for r in second]


# --- the live caller --------------------------------------------------------

def test_the_newsroom_fetch_returns_openalex_cards_when_selected(openalex_http):
    results = _build_results(TOPIC, ["openalex"])
    cards = [r for r in results if r.get("source") == "OpenAlex"]
    assert len(cards) == 3
    assert cards[0]["summary"].startswith(FIRST_ABSTRACT_START)
    assert cards[0]["published_at"] == "1995-02-01"
    assert cards[0]["url"] == f"https://doi.org/{FIRST_DOI}"
    assert cards[0].get("selectable", True) is True


def test_the_newsroom_never_calls_openalex_unless_selected(openalex_http):
    _build_results(TOPIC, None)
    _build_results(TOPIC, ["bls"])
    assert openalex_http == []


def test_an_openalex_outage_becomes_a_warning_card(monkeypatch, openalex_http):
    def broken(url, *args, **kwargs):
        raise requests.ConnectionError("network down")

    monkeypatch.setattr(requests, "get", broken)
    results = _build_results(TOPIC, ["openalex"])
    warnings = [r for r in results if r.get("source") == "OpenAlex"]
    assert len(warnings) == 1
    assert warnings[0].get("selectable") is False
    assert "network down" in warnings[0]["summary"]


def test_an_openalex_card_reaches_the_analyst_prompt_intact(openalex_http):
    cards = [r for r in _build_results(TOPIC, ["openalex"]) if r.get("source") == "OpenAlex"]
    # the brief lives in a Dash store: it must survive a JSON round trip
    stored = json.loads(json.dumps(cards))
    packet = build_newsroom_evidence_packet(stored, question=TOPIC, max_items=96)
    context = ResearchAnalystService().build_prompt(question=TOPIC, raw_items=packet["items"]).context

    assert "OpenAlex" in context
    assert FIRST_ABSTRACT_START in context
    assert "1995-02-01" in context
    assert f"https://doi.org/{FIRST_DOI}" in context
    assert "built-in method" not in context
    assert "Values:" not in context
