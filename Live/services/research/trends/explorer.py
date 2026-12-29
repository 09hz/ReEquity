"""Load the selected series, transform them and put them on one frequency.

Pure: no Dash and no Plotly. Every failure becomes a line in
``TrendResult.errors``; nothing raises out of ``load_trend``.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, replace

from services.research import sources
from services.research.series import (
    EconomicSeries,
    align_to_coarsest,
    change,
    frequency_from_dates,
    index_to_100,
    level,
    pct_change,
    rolling_mean,
    yoy,
)
from services.research.sources import SourceDescriptor

from .registry import published_frequency

TRANSFORMS: dict[str, Callable[..., EconomicSeries]] = {
    "level": level,
    "change": change,
    "pct_change": pct_change,
    "yoy": yoy,
    "rolling_mean": rolling_mean,
    "index_to_100": index_to_100,
}

#: What each transform is called on screen and in a handed-off observation.
TRANSFORM_LABELS = {
    "level": "Level",
    "change": "Change from prior period",
    "pct_change": "Percent change from prior period",
    "yoy": "Percent change from year ago",
    "rolling_mean": "Rolling mean",
    "index_to_100": "Index to 100",
}

FREQUENCY_NAMES = {"D": "daily", "W": "weekly", "M": "monthly", "Q": "quarterly", "A": "annual"}

#: Transforms that count observations back, so a missing period shifts them.
_LAGGED = frozenset({"change", "pct_change", "yoy", "rolling_mean"})
_MONTHS_PER_PERIOD = {"M": 1, "Q": 3, "A": 12}

Fetch = Callable[[SourceDescriptor, str], EconomicSeries]


@dataclass(frozen=True)
class TrendRequest:
    selections: tuple[tuple[str, str], ...]
    transform: str = "level"
    window: int = 3


@dataclass(frozen=True)
class TrendResult:
    series: tuple[EconomicSeries, ...]
    frequency: str
    notes: tuple[str, ...]
    errors: tuple[str, ...]


def load_trend(request: TrendRequest, *, fetch: Fetch | None = None) -> TrendResult:
    notes: list[str] = []
    errors: list[str] = []

    transform = TRANSFORMS.get(request.transform)
    if transform is None:
        errors.append(
            f"Unknown transform {request.transform!r}; choose one of {', '.join(TRANSFORMS)}."
        )
        return TrendResult((), "", (), tuple(errors))

    loaded: list[EconomicSeries] = []
    for source_key, series_id in request.selections:
        descriptor = sources.get(source_key)
        if descriptor is None:
            errors.append(f"{source_key} {series_id}: {source_key!r} is not a registered source.")
            continue
        if not descriptor.has_series:
            errors.append(
                f"{_source_name(descriptor)} {series_id}: this source has no series fetcher. "
                "It can supply links or evidence, but nothing that can be charted."
            )
            continue
        name = f"{_source_name(descriptor)} {series_id}"
        try:
            fetched = fetch(descriptor, series_id) if fetch else descriptor.fetch_series(series_id)
            if not fetched.observations:
                errors.append(f"{name}: the source returned no observations.")
                continue
            fetched = _with_frequency(fetched, descriptor.key, series_id, name, notes)
            if request.transform in _LAGGED:
                _note_gaps(fetched, name, request.transform, notes)
            if request.transform == "rolling_mean":
                result = transform(fetched, request.window)
            else:
                result = transform(fetched)
            if not result.observations:
                errors.append(
                    f"{name}: {request.transform} leaves no points; the series is too short."
                )
                continue
        except Exception as exc:  # any source or parser failure must reach the screen
            errors.append(f"{name}: {exc}" if str(exc) else f"{name}: {type(exc).__name__}")
            continue
        loaded.append(result)

    aligned, frequency = _align(loaded, request.transform, notes, errors)
    if request.transform == "index_to_100":
        _note_index_bases(aligned, notes)
    return TrendResult(tuple(aligned), frequency, tuple(notes), tuple(errors))


def _align(
    loaded: list[EconomicSeries], transform: str, notes: list[str], errors: list[str]
) -> tuple[list[EconomicSeries], str]:
    if len(loaded) < 2:
        return loaded, loaded[0].frequency if loaded else ""

    known = []
    for item in loaded:
        if item.frequency:
            known.append(item)
        else:
            errors.append(
                f"{item.source} {item.series_id}: frequency is unknown, so it cannot be "
                "aligned with other series. Load it on its own."
            )
    try:
        aligned, frequency = align_to_coarsest(known)
    except Exception as exc:
        errors.append(f"Could not align the series: {exc}")
        return [], ""

    for before in known:
        if before.frequency == frequency:
            continue
        note = (
            f"{before.source} {before.series_id} was downsampled from "
            f"{FREQUENCY_NAMES[before.frequency]} to {FREQUENCY_NAMES[frequency]} "
            "(last observation in each period)."
        )
        if transform in _LAGGED:
            note += f" {transform} was computed on the {FREQUENCY_NAMES[before.frequency]} data first."
        notes.append(note)
    return aligned, frequency


def _source_name(descriptor: SourceDescriptor) -> str:
    return descriptor.selector_label or descriptor.display_name


def _with_frequency(
    series: EconomicSeries, source_key: str, series_id: str, name: str, notes: list[str]
) -> EconomicSeries:
    if series.frequency:
        return series
    frequency = published_frequency(source_key, series_id)
    basis = "the publisher's release schedule"
    if not frequency:
        frequency = frequency_from_dates(series.dates)
        basis = "the spacing of its dates"
    if not frequency:
        return series
    notes.append(
        f"{name}: the response stated no frequency; treated as "
        f"{FREQUENCY_NAMES[frequency]}, from {basis}."
    )
    return replace(series, frequency=frequency)


def _note_gaps(series: EconomicSeries, name: str, transform: str, notes: list[str]) -> None:
    step = _MONTHS_PER_PERIOD.get(series.frequency)
    if step is None:
        return
    months = [int(date[:4]) * 12 + int(date[5:7]) for date in series.dates]
    for index in range(1, len(months)):
        if months[index] - months[index - 1] > step:
            notes.append(
                f"{name} has missing periods (first after {series.dates[index - 1]}). "
                f"{transform} counts observations, not calendar periods, so points just "
                "after a gap compare across a longer span than their label says."
            )
            return


def _note_index_bases(series: list[EconomicSeries], notes: list[str]) -> None:
    bases = {item.units for item in series}
    if len(bases) > 1:
        notes.append(
            "Each series is indexed to its own first observation, and those dates differ: "
            + "; ".join(f"{item.source} {item.series_id}: {item.units}" for item in series)
            + "."
        )
