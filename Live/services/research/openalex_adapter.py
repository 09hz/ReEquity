"""OpenAlex works as canonical evidence rows (bd ReEquity-6bk.2).

OpenAlex is an open index of scholarly works. It supplies *mechanism* evidence
-- what published research says about how something works -- and never a
current value, so every row carries ``values == {}`` and is classified
``third_party_context_only``. Citation counts are bibliographic metadata, not
evidence values.

This module is the descriptor's ``fetch`` (see sources/descriptor.py
``EvidenceFetcher``). It must not import the source catalog: the catalog
imports it.
"""
from __future__ import annotations

import time
from typing import TYPE_CHECKING, Any

import requests

from services.research.evidence_row import EvidenceRow
from services.research.http_identity import research_headers

if TYPE_CHECKING:
    from services.research.query_planner import PlannedQuery


WORKS_URL = "https://api.openalex.org/works"
#: OpenAlex field 20: Economics, Econometrics and Finance.
ECONOMICS_FIELD_FILTER = "primary_topic.field.id:20"
SELECT_FIELDS = (
    "id,doi,display_name,publication_year,publication_date,cited_by_count,"
    "open_access,primary_location,authorships,abstract_inverted_index,primary_topic"
)
PER_PAGE = 10
TIMEOUT_SECONDS = 15

# A keyed query cache. The two existing caches in this package are single-value
# SEC ticker-map caches, not keyed query caches, so there is no helper to reuse.
CACHE_TTL_SECONDS = 24 * 60 * 60
CACHE_MAX_ENTRIES = 128
_CACHE: dict[tuple, tuple[float, list[dict[str, Any]]]] = {}

DOI_PREFIXES = ("https://doi.org/", "http://doi.org/", "doi:")


def _bare_doi(doi: Any) -> str:
    text = str(doi or "").strip()
    for prefix in DOI_PREFIXES:
        if text.lower().startswith(prefix):
            return text[len(prefix):]
    return text


def _abstract(inverted_index: Any) -> str:
    """Rebuild an abstract from OpenAlex's word -> positions index."""
    if not isinstance(inverted_index, dict) or not inverted_index:
        return ""
    placed: dict[int, str] = {}
    for word, positions in inverted_index.items():
        for position in positions or ():
            try:
                placed[int(position)] = str(word)
            except (TypeError, ValueError):
                continue
    return " ".join(placed[i] for i in sorted(placed))


def _dict(value: Any) -> dict[str, Any]:
    return value if isinstance(value, dict) else {}


def _authors(authorships: Any) -> list[str]:
    names: list[str] = []
    for authorship in authorships or ():
        name = _dict(_dict(authorship).get("author")).get("display_name")
        if name:
            names.append(str(name))
    return names


def _row(work: dict[str, Any]) -> EvidenceRow:
    openalex_id = str(work.get("id") or "")
    doi = _bare_doi(work.get("doi"))
    open_access = _dict(work.get("open_access"))
    oa_url = str(open_access.get("oa_url") or "")
    source = _dict(_dict(work.get("primary_location")).get("source"))
    return EvidenceRow(
        source_family="OpenAlex",
        source_quality="third_party_context_only",
        evidence_type="scholarly_work",
        title=str(work.get("display_name") or "Untitled work"),
        url=f"https://doi.org/{doi}" if doi else (oa_url or openalex_id),
        row_id=doi or openalex_id,
        tool_name="openalex_works",
        values={},
        confidence="medium",
        metadata={
            "doi": doi,
            "openalex_id": openalex_id,
            "abstract": _abstract(work.get("abstract_inverted_index")),
            "published_at": str(work.get("publication_date") or ""),
            "publication_year": work.get("publication_year"),
            "cited_by_count": work.get("cited_by_count"),
            "authors": _authors(work.get("authorships")),
            "venue": str(source.get("display_name") or ""),
            "is_oa": bool(open_access.get("is_oa", False)),
            "oa_url": oa_url,
            "topic": str(_dict(work.get("primary_topic")).get("display_name") or ""),
        },
    )


def _works(params: dict[str, Any]) -> list[dict[str, Any]]:
    key = tuple(sorted(params.items()))
    now = time.monotonic()
    cached = _CACHE.get(key)
    if cached is not None and now - cached[0] < CACHE_TTL_SECONDS:
        return cached[1]

    response = requests.get(WORKS_URL, params=params, headers=research_headers(), timeout=TIMEOUT_SECONDS)
    response.raise_for_status()
    works = [work for work in (_dict(response.json()).get("results") or []) if isinstance(work, dict)]

    _CACHE.pop(key, None)
    _CACHE[key] = (now, works)
    while len(_CACHE) > CACHE_MAX_ENTRIES:
        _CACHE.pop(next(iter(_CACHE)))
    return works


def fetch_openalex_works(planned: PlannedQuery) -> list[EvidenceRow]:
    """Scholarly works matching the planned query, as canonical evidence rows.

    Network and HTTP errors propagate: the Newsroom caller turns them into a
    warning card.
    """
    params = {
        "search": planned.as_search_text() or planned.normalized,
        "filter": ECONOMICS_FIELD_FILTER,
        "per-page": PER_PAGE,
        "select": SELECT_FIELDS,
    }
    return [_row(work) for work in _works(params)]
