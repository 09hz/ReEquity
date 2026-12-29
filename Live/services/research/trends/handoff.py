"""Hand a trend observation to the research brief (bd ReEquity-liz.12.4).

The Economic Trends screen does not get its own evidence path. An observation
becomes one more item in the Newsroom research brief (the
``newsroom-brief-store``), which is what already feeds both bridges:
``brief_ai_handoff.brief_to_strategy_ai_context`` for the Strategy AI and
``newsroom_evidence_bridge`` -> ``EvidencePacketBuilder`` for the Research
Analyst. The item is shaped like a FRED data card, the shape those bridges were
written for.

What the payload carries, and why:

* ``latest_date`` / ``latest_value`` / ``units`` / ``frequency`` at the top
  level, because ``brief_ai_handoff`` renders exactly those keys.
* The same date, the series id and the frequency in ``metadata``, because the
  evidence bridge and the recency ranker read them from there.
* ``frequency`` as a word ("annual"), never the series layer's code ("A"),
  because the recency profile is chosen by frequency.
* the transform label, in the title, the summary and ``metadata``: a year-on-
  year change is not a level, and the value means nothing without it.
* ``retrieved_at`` -- when the value was fetched -- kept apart from every date
  key the bridge treats as a publication date. Recency must age the
  observation, not the fetch, or a 2019 value fetched today would look current.
"""

from __future__ import annotations

from typing import Any

from services.research import sources
from services.research.series import EconomicSeries
from services.research.sources import SourceAuthority

from .explorer import FREQUENCY_NAMES, TRANSFORM_LABELS, TrendResult
from .registry import KNOWN_SERIES

KIND = "economic-trend-observation"
_CURATED_LABELS = {choice.series_id: choice.label for choice in KNOWN_SERIES}
_OFFICIAL = {SourceAuthority.PRIMARY, SourceAuthority.OFFICIAL}


def observation_items(result: TrendResult, transform: str, window: int = 3) -> list[dict[str, Any]]:
    """One brief item per charted series: its latest point, as charted."""
    return [_item(series, transform, window) for series in result.series if series.observations]


def _item(series: EconomicSeries, transform: str, window: int) -> dict[str, Any]:
    latest = series.observations[-1]
    label = TRANSFORM_LABELS.get(transform, transform)
    if transform == "rolling_mean":
        label = f"{label} ({window} observations)"
    frequency = FREQUENCY_NAMES.get(series.frequency, series.frequency)
    # FRED states no title without an API key; fall back to the curated label.
    title = series.title or _CURATED_LABELS.get(series.series_id) or series.series_id
    descriptor = sources.get(series.source)
    official = descriptor is not None and descriptor.authority in _OFFICIAL
    units = series.units or "units not stated by the source"
    return {
        "id": f"trend-{series.source}-{series.series_id}-{transform}-{latest.date}".lower().replace(
            " ", "-"
        ),
        "title": f"{series.series_id}: {title} ({label})",
        "source": series.source,
        "url": series.source_url,
        "kind": KIND,
        "source_type": "official" if official else "",
        "confidence": "high" if official else "medium",
        "summary": (
            f"{label} of {series.source} {series.series_id} on {latest.date}: "
            f"{latest.value:,.4g} ({units}). Revised-latest value, fetched {series.retrieved_at}; "
            "not the first-published figure. Added from the Economic Trends screen."
        ),
        "latest_date": latest.date,
        "latest_value": latest.value,
        "units": units,
        "frequency": frequency,
        "selectable": True,
        "metadata": {
            "connector": "economic-trends",
            "series_id": series.series_id,
            "frequency": frequency,
            "latest_date": latest.date,
            "latest_value": latest.value,
            "transform": transform,
            "transform_label": label,
            "retrieved_at": series.retrieved_at,
            "revision_basis": series.revision_basis,
            "observation_count": len(series.observations),
        },
    }


def add_to_brief(
    brief: list[dict[str, Any]] | None, items: list[dict[str, Any]], *, added_at: str
) -> tuple[list[dict[str, Any]], str]:
    """The brief with ``items`` appended, and a sentence saying where they landed."""
    current = list(brief or [])
    if not items:
        return current, "Nothing to add. Load a series on the chart first."
    first = len(current) + 1
    for item in items:
        stamped = dict(item)
        stamped["brief_user_selected"] = True
        stamped["brief_added_at"] = added_at
        stamped["brief_added_sequence"] = len(current) + 1
        stamped["brief_selection_id"] = f"trend-{len(current) + 1}-{item.get('id', '')}"
        current.append(stamped)
    positions = f"item {first}" if len(items) == 1 else f"items {first}-{len(current)}"
    return current, (
        f"Added {len(items)} observation(s) to the Newsroom research brief as {positions} "
        f"of {len(current)}. Open Research -> Newsroom -> Research Brief to review them "
        "or send the brief to the AI."
    )
