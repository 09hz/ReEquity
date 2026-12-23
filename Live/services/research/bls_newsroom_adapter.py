"""Newsroom evidence cards built from BLS series (bd ReEquity-liz.11 slice B).

This module used to post to ``api.bls.gov`` itself, sort the rows itself, spell
its own year+period-to-date conversion itself and decide for itself which
observation was "latest" by indexing ``[0]`` of a reverse sort. All of that is
now ``services.research.series.bls_series``, which exists because slice B
needed the same transport and the same parser for the charted-series path --
and two implementations of one concept is a bug, not a migration (AGENTS.md
rule 6). What stays here is the only thing that was ever specific to the
Newsroom: turning a series into a card.

The batch call is deliberate: keyless BLS allows roughly 25 requests a DAY and
25 series per request, so the six series a card set needs must travel in one
request. ``fetch_bls_series_batch`` is that request.
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Iterable, Optional

from services.research.series import (
    EconomicSeries,
    fetch_bls_series_batch,
)
from services.research.series.bls_series import KNOWN_SERIES

#: The series this adapter charts and what they are called. One definition,
#: in the series layer, shared with the charted-series path.
BLS_SERIES = KNOWN_SERIES

#: How many years of history a card needs: enough for a latest and a prior
#: observation with room for a revision, not a decade.
CARD_HISTORY_YEARS = 2


def _source_selected(sources: Optional[Iterable[str]], source_id: str) -> bool:
    if sources is None:
        return True
    return source_id.lower() in {str(s).lower() for s in sources}


def _topic_mentions_bls(topic: str) -> bool:
    text = str(topic or "").lower()
    tokens = [
        "bls",
        "labor",
        "employment",
        "unemployment",
        "jobs",
        "payroll",
        "wage",
        "wages",
        "cpi",
        "ppi",
        "inflation",
        "producer price",
        "consumer price",
    ]
    return any(token in text for token in tokens)


def _series_for_topic(topic: str) -> list[str]:
    text = str(topic or "").lower()
    chosen: list[str] = []

    if any(token in text for token in ["cpi", "consumer price", "inflation"]):
        chosen.extend(["CUSR0000SA0", "CUSR0000SA0L1E"])
    if any(token in text for token in ["ppi", "producer price", "input cost"]):
        chosen.append("WPUFD4")
    if any(token in text for token in ["unemployment", "labor", "jobs", "employment"]):
        chosen.extend(["LNS14000000", "CES0000000001"])
    if any(token in text for token in ["wage", "wages", "earnings", "hourly"]):
        chosen.append("CES0500000003")

    if not chosen:
        chosen = [
            "CUSR0000SA0",
            "CUSR0000SA0L1E",
            "WPUFD4",
            "LNS14000000",
            "CES0000000001",
            "CES0500000003",
        ]

    seen: set[str] = set()
    output: list[str] = []
    for sid in chosen:
        sid = sid.upper()
        if sid in BLS_SERIES and sid not in seen:
            seen.add(sid)
            output.append(sid)
    return output


def _as_float(value: Any) -> float | None:
    try:
        return float(str(value).replace(",", ""))
    except Exception:
        return None


def _format_number(value: Any) -> str:
    num = _as_float(value)
    if num is None:
        return str(value or "n/a")
    if abs(num) >= 1000:
        return f"{num:,.3f}".rstrip("0").rstrip(".")
    return f"{num:.3f}".rstrip("0").rstrip(".")


def _format_change(value: Any) -> str:
    num = _as_float(value)
    if num is None:
        return "n/a"
    sign = "+" if num >= 0 else ""
    return f"{sign}{num:.3f}".rstrip("0").rstrip(".")


def _card(series: EconomicSeries, *, topic: str, index: int) -> dict[str, Any]:
    """One Newsroom card from one series.

    "Latest" is ``series.last_observation`` rather than a local sort: the
    series layer guarantees ascending order in ``EconomicSeries.__post_init__``,
    which is precisely the guarantee that did not exist when two modules
    disagreed about whether ``[0]`` or ``[-1]`` was the newest row.
    """
    series_id = series.series_id
    info = BLS_SERIES.get(series_id, {})

    latest = series.last_observation
    previous = series.observations[-2] if len(series.observations) > 1 else None

    latest_value = latest.value if latest is not None else None
    previous_value = previous.value if previous is not None else None
    latest_date = latest.date if latest is not None else ""
    previous_date = previous.date if previous is not None else ""
    change = (
        latest_value - previous_value
        if latest_value is not None and previous_value is not None
        else None
    )

    unit = series.units or info.get("unit") or "value"
    frequency = info.get("frequency") or series.frequency or "unknown"
    title = series.title or info.get("title") or series_id
    category = info.get("category") or "macro_data"
    source_url = series.source_url

    summary = (
        f"Latest BLS value for {series_id}: {_format_number(latest_value)} on {latest_date or 'n/a'} "
        f"({unit}, {frequency}). Prior value: {_format_number(previous_value)} on {previous_date or 'n/a'}; "
        f"change vs prior: {_format_change(change)}."
    )
    evidence_status = "readable BLS data row"

    metadata = {
        "series_id": series_id,
        "title": title,
        "latest_value": latest_value,
        "latest_date": latest_date,
        "previous_value": previous_value,
        "previous_date": previous_date,
        "change": change,
        "unit": unit,
        "units": unit,
        "frequency": frequency,
        "category": category,
        "source_url": source_url,
        "evidence_status": evidence_status,
        "topic": topic,
    }

    return {
        "id": f"bls-data-{index}-{series_id.lower()}",
        "brief_selection_id": f"bls-data-{index}-{series_id.lower()}",
        "brief_dedupe_key": f"bls:{series_id}:{latest_date}",
        "title": f"{series_id}: {title}",
        "summary": summary,
        "url": source_url,
        "source": "BLS",
        "kind": "bls-data",
        "confidence": "high",
        "source_type": "macro_data",
        "selectable": True,
        "needs_manual_search": False,
        "evidence_status": evidence_status,
        "metadata": metadata,
        **metadata,
    }


def _blank_card(series_id: str, *, topic: str, index: int) -> dict[str, Any]:
    """A card for a series BLS answered about with no readable observations.

    Kept rather than dropped: a series that silently vanishes from the card set
    is indistinguishable from one that was never asked for.
    """
    info = BLS_SERIES.get(series_id, {})
    evidence_status = "blank or incomplete BLS row"
    metadata = {
        "series_id": series_id,
        "title": info.get("title") or series_id,
        "latest_value": None,
        "latest_date": "",
        "previous_value": None,
        "previous_date": "",
        "change": None,
        "unit": info.get("unit") or "value",
        "units": info.get("unit") or "value",
        "frequency": info.get("frequency") or "unknown",
        "category": info.get("category") or "macro_data",
        "source_url": f"https://data.bls.gov/timeseries/{series_id}",
        "evidence_status": evidence_status,
        "topic": topic,
    }
    return {
        "id": f"bls-data-{index}-{series_id.lower()}",
        "brief_selection_id": f"bls-data-{index}-{series_id.lower()}",
        "brief_dedupe_key": f"bls:{series_id}:",
        "title": f"{series_id}: {metadata['title']}",
        "summary": (
            f"BLS structured fetch attempted for {series_id}, but no readable observations were returned. "
            "Treat this as blank or incomplete evidence."
        ),
        "url": metadata["source_url"],
        "source": "BLS",
        "kind": "bls-data-warning",
        "confidence": "low",
        "source_type": "macro_data",
        "selectable": True,
        "needs_manual_search": False,
        "evidence_status": evidence_status,
        "metadata": metadata,
        **metadata,
    }


def build_bls_newsroom_items(topic: str, sources: Optional[Iterable[str]] = None, limit: int = 10) -> list[dict[str, Any]]:
    if not (_source_selected(sources, "bls") or _topic_mentions_bls(topic)):
        return []

    series_ids = _series_for_topic(topic)
    if not series_ids:
        return []

    current_year = datetime.now(timezone.utc).year
    fetched = fetch_bls_series_batch(
        series_ids,
        start_year=current_year - CARD_HISTORY_YEARS,
        end_year=current_year,
    )

    items: list[dict[str, Any]] = []
    for index, series_id in enumerate(series_ids, start=1):
        series = fetched.get(series_id)
        if series is None:
            items.append(_blank_card(series_id, topic=topic, index=index))
            continue
        items.append(_card(series, topic=topic, index=index))
    return items[:limit]


def extend_results_with_bls(topic: str, sources: Optional[Iterable[str]], results: list[dict[str, Any]] | None) -> list[dict[str, Any]]:
    base = list(results or [])
    if not (_source_selected(sources, "bls") or _topic_mentions_bls(topic)):
        return base

    try:
        bls_items = build_bls_newsroom_items(topic, sources=sources)
    except Exception as exc:
        error_id = "bls-data-error"
        return [
            {
                "id": error_id,
                "brief_selection_id": error_id,
                "title": "BLS structured data unavailable",
                "summary": f"BLS UI integration could not build structured cards: {exc}",
                "url": "https://www.bls.gov/developers/",
                "source": "BLS",
                "kind": "bls-data-warning",
                "confidence": "low",
                "source_type": "macro_data",
                "selectable": True,
                "needs_manual_search": False,
                "evidence_status": "blank or incomplete BLS row",
                "metadata": {"connector": "bls", "error": str(exc)},
            },
            *base,
        ]

    seen: set[str] = set()
    output: list[dict[str, Any]] = []
    for item in [*bls_items, *base]:
        key = str(item.get("brief_dedupe_key") or item.get("id") or item.get("url") or item.get("title") or "")
        if key and key in seen:
            continue
        output.append(item)
        if key:
            seen.add(key)
    return output
