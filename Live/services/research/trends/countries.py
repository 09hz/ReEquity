"""Compare one indicator across several countries (bd ReEquity-liz.12.3).

Only a source whose descriptor has ``country_series`` can do this; today that
is the World Bank alone. The comparison is a list of explorer selections, one
per country, loaded through ``load_trend`` -- there is no second fetch, transform
or alignment path here.

Pure: no Dash and no Plotly. Nothing raises out of ``compare_countries``.
"""

from __future__ import annotations

from dataclasses import dataclass

from services.research import sources
from services.research.sources import SourceDescriptor

from .explorer import Fetch, TrendRequest, TrendResult, load_trend

#: One colour per country on the shared chart; the explorer caps itself the same way.
MAX_COUNTRIES = 8


@dataclass(frozen=True)
class CountryComparison:
    result: TrendResult
    #: Requested countries with no series on the chart, as "Name (CODE)".
    missing: tuple[str, ...]
    #: Notes from this layer, ahead of the explorer's own.
    notes: tuple[str, ...] = ()


def country_sources() -> tuple[SourceDescriptor, ...]:
    """Sources that can fetch one indicator per country."""
    return tuple(
        source
        for source in sources.all_sources()
        if source.has_series and source.country_series is not None
    )


def coverage_statement() -> str:
    """Which sources the comparison covers, and why the others are absent."""
    capable = [_name(source) for source in country_sources()]
    if not capable:
        return (
            "No wired source can fetch one indicator per country, so there is nothing to compare."
        )
    others = [
        _name(source)
        for source in sources.all_sources()
        if source.has_series and source.country_series is None
    ]
    text = f"Country comparison uses {', '.join(capable)} indicators only."
    if others:
        text += f" {', '.join(others)} series are not split by country."
    return text + " A source with no series fetcher cannot be charted at all."


def compare_countries(
    source_key: str,
    indicator: str,
    countries: list[str] | tuple[str, ...],
    transform: str = "level",
    window: int = 3,
    *,
    fetch: Fetch | None = None,
) -> CountryComparison:
    descriptor = sources.get(source_key)
    if descriptor is None:
        return _refused(f"{source_key!r} is not a registered source.")
    spec = descriptor.country_series
    if spec is None or not descriptor.has_series:
        return _refused(f"{_name(descriptor)} cannot compare countries. {coverage_statement()}")
    if not str(indicator or "").strip():
        return _refused("Choose an indicator.")

    codes = [str(code).strip().upper() for code in countries or () if str(code).strip()]
    codes = list(dict.fromkeys(codes))
    if not codes:
        return _refused("Choose at least one country.")
    notes: list[str] = []
    if len(codes) > MAX_COUNTRIES:
        notes.append(
            f"Only the first {MAX_COUNTRIES} countries are compared; dropped: "
            + ", ".join(_country_name(spec.countries, code) for code in codes[MAX_COUNTRIES:])
            + "."
        )
        codes = codes[:MAX_COUNTRIES]

    requested: dict[str, str] = {}
    errors: list[str] = []
    for code in codes:
        try:
            requested[code] = spec.series_id(code, indicator)
        except ValueError as exc:
            errors.append(f"{_country_name(spec.countries, code)}: {exc}")

    result = load_trend(
        TrendRequest(
            selections=tuple((descriptor.key, series_id) for series_id in requested.values()),
            transform=transform,
            window=window,
        ),
        fetch=fetch,
    )
    charted = {item.series_id.upper() for item in result.series}
    missing = [
        _country_name(spec.countries, code)
        for code in codes
        if code not in requested or requested[code].upper() not in charted
    ]
    if errors:
        result = TrendResult(
            result.series, result.frequency, result.notes, tuple(errors) + result.errors
        )
    return CountryComparison(result, tuple(missing), tuple(notes))


def _refused(reason: str) -> CountryComparison:
    return CountryComparison(TrendResult((), "", (), (reason,)), ())


def _name(descriptor: SourceDescriptor) -> str:
    return descriptor.selector_label or descriptor.display_name


def _country_name(countries: tuple[tuple[str, str], ...], code: str) -> str:
    name = dict(countries).get(code)
    return f"{name} ({code})" if name else code
