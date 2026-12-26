from __future__ import annotations

from dataclasses import dataclass, field
import re
from typing import Iterable

from services.research.sources import all_sources, get, normalize


@dataclass(frozen=True)
class SourceRoute:
    source_id: str
    source_name: str
    relevance: str
    reason: str
    include: bool = True
    topics: tuple[str, ...] = field(default_factory=tuple)

    @property
    def is_relevant(self) -> bool:
        return self.include and self.relevance not in {"skip", "not-relevant"}


@dataclass(frozen=True)
class QueryProfile:
    original: str
    normalized: str
    topics: tuple[str, ...]
    tickers: tuple[str, ...]
    expanded_terms: tuple[str, ...]


_STOP_TICKERS = {"CPI", "PCE", "GDP", "FOMC", "API", "USA", "USD", "RATE", "RATES", "DEBT", "TIPS"}


def normalize_source_id(source: str) -> str:
    return normalize(source)


def normalize_query(query: str) -> str:
    return " ".join(str(query or "").strip().split())


def extract_tickers(query: str) -> tuple[str, ...]:
    words = re.findall(r"\$?[A-Za-z]{1,8}", str(query or ""))
    # A source's own key ("SEC", "FED") is not a ticker; the catalog says which.
    stop = _STOP_TICKERS | {source.key.upper() for source in all_sources()}
    tickers: list[str] = []
    for word in words:
        raw = word.strip("$")
        clean = raw.upper()
        if 1 <= len(clean) <= 5 and clean.isalpha() and raw == clean and clean not in stop:
            tickers.append(clean)
    return tuple(dict.fromkeys(tickers))


def classify_query(query: str) -> QueryProfile:
    normalized = normalize_query(query)
    lowered = normalized.lower()
    topics: set[str] = set()
    expanded: list[str] = [normalized] if normalized else []

    def has(*words: str) -> bool:
        return any(word in lowered for word in words)

    if has("inflation", "cpi", "pce", "consumer price", "core price", "deflator"):
        topics.update({"inflation", "macro"})
        expanded += ["inflation", "CPI", "Consumer Price Index", "core CPI", "PCE price index", "core PCE", "CPIAUCSL", "CPILFESL", "PCEPI"]

    if has("rate", "rates", "fed funds", "interest", "yield", "treasury yield", "fomc"):
        topics.update({"rates", "macro"})
        expanded += ["federal funds rate", "Fed funds", "Treasury yields", "FOMC", "FEDFUNDS"]

    if has("jobs", "employment", "unemployment", "payroll", "wages", "labor"):
        topics.update({"labor", "macro"})
        expanded += ["unemployment rate", "nonfarm payrolls", "wages", "labor market", "UNRATE", "PAYEMS"]

    if has("gdp", "growth", "recession", "nipa", "consumer spending", "income"):
        topics.update({"growth", "macro"})
        expanded += ["GDP", "real GDP", "NIPA", "personal income", "consumer spending"]

    if has("debt", "deficit", "outlays", "receipts", "spending", "treasury statement", "public debt", "fiscal", "interest expense"):
        topics.update({"fiscal", "treasury"})
        expanded += ["public debt", "federal deficit", "receipts", "outlays", "monthly treasury statement"]

    if has("filing", "10-k", "10q", "10-q", "8-k", "edgar", "sec filing", "earnings", "company facts"):
        topics.update({"filings", "company"})

    tickers = extract_tickers(normalized)
    if tickers:
        topics.add("company")

    if has("news", "article", "headline", "today", "latest"):
        topics.add("news")

    if not topics and normalized:
        topics.add("general")

    return QueryProfile(normalized, normalized, tuple(sorted(topics)), tickers, tuple(dict.fromkeys(t for t in expanded if str(t).strip())))


def route_source_for_query(source: str, query: str) -> SourceRoute:
    profile = classify_query(query)
    sid = normalize_source_id(source)
    topics = set(profile.topics)
    descriptor = get(sid)
    name = (
        descriptor.route_name or descriptor.selector_label or descriptor.display_name
        if descriptor
        else str(source or "Source")
    )

    if descriptor:
        relevance, reason, include = descriptor.route_builder(topics, name)
        return SourceRoute(sid, name, relevance, reason, include, profile.topics)
    return SourceRoute(sid, name, "low", "Unrecognized source; use as fallback only.", True, profile.topics)


def route_sources_for_query(query: str, source_ids: Iterable[str] | None = None, *, include_skipped: bool = True) -> list[SourceRoute]:
    requested = [normalize_source_id(s) for s in (source_ids or []) if str(s).strip()]
    if not requested:
        # Unasked, route only sources enabled by default; an opt-in source
        # (OpenAlex) is reached only by an explicit request (bd ReEquity-5ou).
        requested = [
            source.key
            for source in sorted(all_sources(), key=lambda item: item.route_priority)
            if source.enabled_by_default
        ]
    routes = [route_source_for_query(source, query) for source in dict.fromkeys(requested)]
    return routes if include_skipped else [route for route in routes if route.is_relevant]
