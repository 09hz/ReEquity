from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any
from urllib.parse import quote_plus

from services.research.query_planner import PlannedQuery, plan_query
from services.research.source_relevance import classify_query, route_source_for_query, normalize_source_id, route_sources_for_query
from services.research.sources import get


@dataclass(frozen=True)
class ResearchLink:
    title: str
    source: str
    url: str
    result_type: str = "search"
    summary: str = ""
    confidence: str = "manual-search"
    needs_manual_search: bool = False
    metadata: dict[str, Any] = field(default_factory=dict)


def _q(text: str) -> str:
    return quote_plus(str(text or "").strip())


def _first_ticker(planned: PlannedQuery) -> str | None:
    return planned.tickers[0] if planned.tickers else None


def build_source_search_links(query: str, source_ids: list[str] | tuple[str, ...] | None = None, *, include_skipped: bool = True) -> list[ResearchLink]:
    planned = plan_query(query, selected_sources=source_ids)
    profile = classify_query(query)
    sources = [normalize_source_id(s) for s in (source_ids or []) if str(s).strip()]
    if not sources:
        sources = [route.source_id for route in route_sources_for_query(query, include_skipped=False)]

    links: list[ResearchLink] = []
    for source in dict.fromkeys(sources):
        route = route_source_for_query(source, query)
        if not route.is_relevant:
            if include_skipped:
                links.append(ResearchLink(
                    title=f"Skipped {route.source_name}: not relevant for '{profile.normalized or 'this query'}'",
                    source=route.source_name,
                    url="",
                    result_type="skipped",
                    summary=route.reason,
                    confidence="not-relevant",
                    metadata={"source_id": route.source_id, "relevance": route.relevance, "selectable": False},
                ))
            continue
        links.extend(_links_for_source(planned, source, route.relevance, route.reason))
    return links


def _series_link(series_id: str, label: str, summary: str, *, confidence: str = "high") -> ResearchLink:
    return ResearchLink(
        title=f"FRED series: {label} ({series_id})",
        source="FRED",
        url=f"https://fred.stlouisfed.org/series/{series_id}",
        result_type="official-series",
        summary=summary,
        confidence=confidence,
        metadata={"series_id": series_id, "selectable": True},
    )


def _links_for_source(planned: PlannedQuery, source: str, relevance: str, reason: str) -> list[ResearchLink]:
    source = normalize_source_id(source)
    descriptor = get(source)
    if descriptor:
        # A known fetch-only source has no page to link to. It must not fall
        # through to the unknown-source Google fallback below.
        if descriptor.link_builder is None:
            return []
        return descriptor.link_builder(planned, relevance, reason)
    return [ResearchLink(
        f"{source} fallback search: {planned.normalized}",
        source,
        f"https://www.google.com/search?q={_q(source + ' ' + planned.normalized)}",
        "fallback-search",
        "Fallback search for an unrecognized source.",
        "low",
        True,
        {"selectable": True},
    )]
