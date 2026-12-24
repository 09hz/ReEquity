"""The series a user can pick on the Economic Trends screen.

Nothing is listed here: which sources can chart, and the curated series ids of
each, both come from the source catalog.
"""

from __future__ import annotations

from dataclasses import dataclass

from services.research import sources
from services.research.sources import SourceDescriptor


@dataclass(frozen=True)
class SeriesChoice:
    source_key: str
    series_id: str
    label: str
    group: str


def chartable_sources() -> tuple[SourceDescriptor, ...]:
    return tuple(source for source in sources.all_sources() if source.has_series)


KNOWN_SERIES: tuple[SeriesChoice, ...] = tuple(
    SeriesChoice(source.key, entry.series_id, entry.label, entry.group)
    for source in chartable_sources()
    for entry in source.series_catalog
)


def choices_for(source_key: str) -> tuple[SeriesChoice, ...]:
    key = sources.normalize(source_key)
    return tuple(choice for choice in KNOWN_SERIES if choice.source_key == key)


def published_frequency(source_key: str, series_id: str) -> str:
    """The publisher's release frequency for a curated series, else "".

    Used only when a fetched series does not state one: FRED states none without
    an API key, and BLS infers it from date spacing, which one missing month
    defeats. Without this, yoy and multi-series alignment fail on a stock
    install.
    """
    source = sources.get(source_key)
    entries = source.series_catalog if source else ()
    return next((entry.frequency for entry in entries if entry.series_id == series_id), "")
