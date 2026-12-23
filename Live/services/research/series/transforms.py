"""Series transforms, computed once here and never per source (bd ReEquity-liz.11).

Every function takes an ``EconomicSeries`` and returns an ``EconomicSeries``,
so they compose: ``yoy(rolling_mean(series, 3))``.

Honest at the edges
-------------------
A lag-N transform DROPS its first N points. It does not zero-fill, it does not
carry the first value forward, and it does not emit a point whose value was
computed from nothing. That is the whole reason these live in one place: the
three ad-hoc FRED call sites each computed their own "change vs prior" inline,
and a reader could not tell from the output whether a leading point was data or
padding. Here the output LENGTH tells you, and the tests assert the length as
well as the values.

``units`` is rewritten where the transform leaves the original units behind.
A percent change of an index is not an index; labelling it as one is the kind
of quiet mislabel this layer exists to prevent.
"""

from __future__ import annotations

from datetime import date

from .models import EconomicSeries, Observation

#: Integer year-over-year lag by frequency. Daily is deliberately absent:
#: calendar-day gaps vary with weekends and holidays, so no integer lag is
#: correct for it and ``yoy`` matches by DATE instead. See ``yoy``.
PERIODS_PER_YEAR = {"A": 1, "Q": 4, "M": 12, "W": 52}


def _observations(series: EconomicSeries) -> tuple[Observation, ...]:
    return series.observations


def level(series: EconomicSeries) -> EconomicSeries:
    """Identity. Present so a caller can name the untransformed case."""
    return series


def change(series: EconomicSeries, *, periods: int = 1) -> EconomicSeries:
    """First difference over ``periods``. Output is ``len(input) - periods``."""
    periods = _positive(periods, "periods")
    rows = _observations(series)
    out = tuple(
        Observation(date=rows[index].date, value=rows[index].value - rows[index - periods].value)
        for index in range(periods, len(rows))
    )
    return series.with_observations(out, units=_derived_units(series.units, f"change over {periods} period(s)"))


def pct_change(series: EconomicSeries, *, periods: int = 1) -> EconomicSeries:
    """Percent change over ``periods``, in percent (not a fraction).

    A point whose base value is zero is DROPPED, not emitted as infinity: an
    undefined percentage is not a data point.
    """
    periods = _positive(periods, "periods")
    rows = _observations(series)
    out: list[Observation] = []
    for index in range(periods, len(rows)):
        base = rows[index - periods].value
        if base == 0:
            continue
        out.append(
            Observation(date=rows[index].date, value=(rows[index].value - base) / base * 100.0)
        )
    return series.with_observations(tuple(out), units="Percent change")


def yoy(series: EconomicSeries) -> EconomicSeries:
    """Year-over-year percent change, lagged by the series FREQUENCY.

    A fixed lag of 12 is right for a monthly series and wrong for every other
    one: quarterly GDP lags by 4, annual data by 1. The lag comes from
    ``series.frequency``.

    Daily series are matched by DATE -- the latest observation on or before the
    same calendar day a year earlier -- because weekends and holidays make the
    number of daily observations in a year vary. Points with no such match are
    dropped.

    An unknown frequency (``""``) raises: guessing a lag is how a yearly change
    silently becomes a monthly one.
    """
    rows = _observations(series)
    frequency = series.frequency

    if frequency == "":
        raise ValueError(
            f"{series.series_id or 'series'}: yoy needs a frequency to pick its lag, and this "
            "series does not declare one. Fetch the metadata, or pick an explicit transform."
        )

    if frequency == "D":
        out = tuple(_daily_yoy(rows))
        return series.with_observations(out, units="Percent change from year ago")

    lag = PERIODS_PER_YEAR[frequency]
    out_rows: list[Observation] = []
    for index in range(lag, len(rows)):
        base = rows[index - lag].value
        if base == 0:
            continue
        out_rows.append(
            Observation(date=rows[index].date, value=(rows[index].value - base) / base * 100.0)
        )
    return series.with_observations(tuple(out_rows), units="Percent change from year ago")


def _daily_yoy(rows: tuple[Observation, ...]) -> list[Observation]:
    parsed = [(_parse_date(row.date), row) for row in rows]
    out: list[Observation] = []
    cursor = 0
    for target_date, row in parsed:
        try:
            year_ago = target_date.replace(year=target_date.year - 1)
        except ValueError:  # 29 February
            year_ago = target_date.replace(year=target_date.year - 1, day=28)
        match: Observation | None = None
        while cursor + 1 < len(parsed) and parsed[cursor + 1][0] <= year_ago:
            cursor += 1
        candidate_date, candidate = parsed[cursor]
        if candidate_date <= year_ago and candidate_date != target_date:
            match = candidate
        if match is None or match.value == 0:
            continue
        out.append(Observation(date=row.date, value=(row.value - match.value) / match.value * 100.0))
    return out


def rolling_mean(series: EconomicSeries, window: int) -> EconomicSeries:
    """Trailing mean over ``window`` observations. Output is ``len(input) - window + 1``.

    The first ``window - 1`` points have no full window behind them and are
    dropped rather than averaged over a partial one.
    """
    window = _positive(window, "window")
    rows = _observations(series)
    out = tuple(
        Observation(
            date=rows[index].date,
            value=sum(row.value for row in rows[index - window + 1 : index + 1]) / window,
        )
        for index in range(window - 1, len(rows))
    )
    return series.with_observations(out, units=_derived_units(series.units, f"{window}-period mean"))


def index_to_100(series: EconomicSeries, base_date: str | None = None) -> EconomicSeries:
    """Rescale so the base observation equals 100.

    ``base_date`` defaults to the FIRST observation. A base_date not present in
    the series, or whose value is zero, raises rather than silently picking a
    neighbour: an index whose base is not the date on the label is a lie about
    the chart.
    """
    rows = _observations(series)
    if not rows:
        return series.with_observations((), units=_indexed_units(base_date or ""))

    if base_date is None:
        base = rows[0]
    else:
        matches = [row for row in rows if row.date == base_date]
        if not matches:
            raise ValueError(
                f"{series.series_id or 'series'}: base_date {base_date!r} is not an observation "
                f"in this series (it runs {rows[0].date} to {rows[-1].date})"
            )
        base = matches[0]

    if base.value == 0:
        raise ValueError(
            f"{series.series_id or 'series'}: cannot index to 100 on {base.date}, whose value is 0"
        )

    out = tuple(
        Observation(date=row.date, value=row.value / base.value * 100.0) for row in rows
    )
    return series.with_observations(out, units=_indexed_units(base.date))


def _indexed_units(base_date: str) -> str:
    return f"Index ({base_date} = 100)" if base_date else "Index (base = 100)"


def _derived_units(units: str, suffix: str) -> str:
    return f"{units}, {suffix}" if units else suffix


def _positive(value: int, name: str) -> int:
    number = int(value)
    if number < 1:
        raise ValueError(f"{name} must be at least 1, got {value!r}")
    return number


def _parse_date(text: str) -> date:
    return date.fromisoformat(text)
