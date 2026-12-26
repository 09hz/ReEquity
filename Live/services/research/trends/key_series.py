"""The KEY SERIES panel: what the economy is doing as of the last data we have.

Pure: no Dash and no Plotly. Every series is loaded through
``explorer.load_trend``, the same path the explorer uses, one series per call so
that nothing is downsampled to another card's frequency.

Nothing here invents a number. A card whose series failed carries the error
text; a value that cannot be computed is ``None`` with the reason beside it, and
is never replaced by an older observation.
"""

from __future__ import annotations

import math
import time
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
from dataclasses import dataclass
from datetime import date

from services.research.series import EconomicSeries, Observation, change, pct_change

from .explorer import Fetch, TrendRequest, load_trend
from .registry import choices_for

#: The historical range is measured over this many years up to the as-of date,
WINDOW_YEARS = 10
#: and is UNKNOWN unless the data reaches back at least this far
MIN_YEARS = 5
#: with at least this many values.
MIN_OBSERVATIONS = 20

#: Series loaded at once. Small on purpose: FRED rate-limits, and a refusal
#: rendered as an error on half the panel is worse than a slow panel.
WORKERS = 4
#: How long the panel waits for one series once it has started. Measured
#: 2026-12-26: all twelve take ~2 s cold and ~0.05 s warm, so this only bites
#: on a dead or hanging source, where the HTTP client alone would spend up to
#: three 12-second attempts per series.
SERIES_TIMEOUT_SECONDS = 20.0
_POLL_SECONDS = 0.05

_MONTHS_PER_PERIOD = {"M": 1, "Q": 3, "A": 12}


@dataclass(frozen=True)
class KeySeries:
    """One curated card. The id and label live in the source catalog."""

    group: str
    series_id: str
    measure: str  # "level", "yoy" or "change" (from the prior period)
    unit: str  # FRED states no units without an API key
    change_unit: str
    source_key: str = "fred"


KEY_SERIES: tuple[KeySeries, ...] = (
    KeySeries("Growth", "GDPC1", "yoy", "% year over year", "pp"),
    KeySeries("Growth", "INDPRO", "yoy", "% year over year", "pp"),
    KeySeries("Inflation", "CPIAUCSL", "yoy", "% year over year", "pp"),
    KeySeries("Inflation", "CPILFESL", "yoy", "% year over year", "pp"),
    KeySeries("Inflation", "PCEPI", "yoy", "% year over year", "pp"),
    KeySeries("Labour", "UNRATE", "level", "%", "pp"),
    KeySeries("Labour", "PAYEMS", "change", "thousand jobs added in the period", "thousand"),
    KeySeries("Rates", "FEDFUNDS", "level", "%", "pp"),
    KeySeries("Rates", "DGS2", "level", "%", "pp"),
    KeySeries("Rates", "DGS10", "level", "%", "pp"),
    KeySeries("Credit", "BAA10Y", "level", "pp over 10-year Treasury", "pp"),
    KeySeries("Credit", "DRCCLACBS", "level", "% of balances", "pp"),
)


@dataclass(frozen=True)
class KeySeriesCard:
    series_id: str
    label: str
    group: str
    source_key: str
    measure: str
    unit: str
    change_unit: str
    value: float | None = None
    as_of: str = ""
    value_unknown: str = ""  # why ``value`` is None
    change: float | None = None
    change_from: str = ""  # date of the value the change is measured against
    percentile: float | None = None
    window_start: str = ""
    window_end: str = ""
    window_count: int = 0
    low: float | None = None
    high: float | None = None
    range_unknown: str = ""  # why ``percentile`` is None
    source_url: str = ""
    retrieved_at: str = ""
    notes: tuple[str, ...] = ()
    error: str = ""


def build_key_series(
    *,
    fetch: Fetch | None = None,
    workers: int = WORKERS,
    timeout_seconds: float = SERIES_TIMEOUT_SECONDS,
) -> tuple[KeySeriesCard, ...]:
    """One card per curated series, in panel order. Never raises.

    The series load on a small pool, and the panel waits at most
    ``timeout_seconds`` for each one from the moment it starts. A series that
    has not answered by then gets a card saying so; its thread is abandoned,
    not killed, and its slot is lost until it returns, so the whole panel is
    also capped at the time the pool needs for every series to have had its
    turn.
    """
    specs = KEY_SERIES
    cards: list[KeySeriesCard | None] = [None] * len(specs)
    started: dict[int, float] = {}

    def run(index: int) -> KeySeriesCard:
        started[index] = time.monotonic()
        return _card(specs[index], fetch)

    pool = ThreadPoolExecutor(max_workers=max(1, workers), thread_name_prefix="key-series")
    try:
        futures = {pool.submit(run, index): index for index in range(len(specs))}
        waves = math.ceil(len(specs) / max(1, workers))
        panel_deadline = time.monotonic() + timeout_seconds * waves
        pending = set(futures)
        while pending:
            done, pending = wait(pending, timeout=_POLL_SECONDS, return_when=FIRST_COMPLETED)
            for future in done:
                index = futures[future]
                try:
                    cards[index] = future.result()
                except Exception as exc:  # _card catches its own; this is the backstop
                    cards[index] = _failed(
                        specs[index], f"{specs[index].series_id}: {exc or type(exc).__name__}"
                    )
            now = time.monotonic()
            for future in list(pending):
                index = futures[future]
                begun = started.get(index)
                if begun is not None and now - begun >= timeout_seconds:
                    reason = f"no answer within {timeout_seconds:g} seconds; the panel stopped waiting."
                elif now >= panel_deadline:
                    reason = "not loaded; the panel ran out of time waiting for slower series."
                else:
                    continue
                pending.discard(future)
                future.cancel()
                cards[index] = _failed(specs[index], f"{specs[index].series_id}: {reason}")
    finally:
        pool.shutdown(wait=False, cancel_futures=True)
    return tuple(card for card in cards if card is not None)


def _identity(spec: KeySeries) -> dict[str, str]:
    return {
        "series_id": spec.series_id,
        "label": _label(spec),
        "group": spec.group,
        "source_key": spec.source_key,
        "measure": spec.measure,
        "unit": spec.unit,
        "change_unit": spec.change_unit,
    }


def _failed(spec: KeySeries, error: str) -> KeySeriesCard:
    return KeySeriesCard(**_identity(spec), error=error)


def _card(spec: KeySeries, fetch: Fetch | None) -> KeySeriesCard:
    identity = _identity(spec)
    try:
        result = load_trend(
            TrendRequest(selections=((spec.source_key, spec.series_id),)), fetch=fetch
        )
        if not result.series:
            error = "; ".join(result.errors) or f"{spec.series_id}: nothing was loaded."
            return KeySeriesCard(**identity, error=error)
        series = result.series[0]
        return KeySeriesCard(
            **identity,
            **_measure(series, spec.measure),
            source_url=series.source_url,
            retrieved_at=series.retrieved_at,
            notes=result.notes,
        )
    except Exception as exc:  # one broken series must not take the panel down
        return KeySeriesCard(
            **identity, error=f"{spec.series_id}: {exc or type(exc).__name__}"
        )


def _label(spec: KeySeries) -> str:
    return next(
        (c.label for c in choices_for(spec.source_key) if c.series_id == spec.series_id),
        spec.series_id,
    )


def _measure(series: EconomicSeries, measure: str) -> dict[str, object]:
    """Value, change and range of ``measure``, as of the last raw observation."""
    points = [p for p in _derive(series, measure) if math.isfinite(p.value)]
    as_of = series.observations[-1].date

    if not points or points[-1].date != as_of:
        reason = (
            "the latest observation has no usable comparison period "
            "(missing data, too little history or a zero base)"
            if measure != "level"
            else "the latest observation is not a finite number"
        )
        return {"as_of": as_of, "value_unknown": reason, "range_unknown": "no current value"}

    current = points[-1]
    fields: dict[str, object] = {"as_of": as_of, "value": current.value}
    if len(points) > 1:
        fields["change"] = current.value - points[-2].value
        fields["change_from"] = points[-2].date
    fields.update(_range(points))
    return fields


def _derive(series: EconomicSeries, measure: str) -> tuple[Observation, ...]:
    """The displayed series.

    ``yoy`` and ``change`` count observations back, so after a missing period
    they compare across a longer span than their label says. Here the base is
    picked by DATE and the transform applied to that pair; a point whose base
    period is missing is left out.
    """
    if measure == "level":
        return series.observations
    step = _MONTHS_PER_PERIOD.get(series.frequency)
    if step is None:
        raise ValueError(f"cannot compute {measure}: frequency {series.frequency!r} is not M, Q or A")
    transform, span = (pct_change, 12) if measure == "yoy" else (change, step)
    by_month = {_month_number(p.date): p for p in series.observations}
    derived: list[Observation] = []
    for point in series.observations:
        base = by_month.get(_month_number(point.date) - span)
        if base is not None:
            derived.extend(transform(series.with_observations((base, point))).observations)
    return tuple(derived)


def _range(points: list[Observation]) -> dict[str, object]:
    current = points[-1]
    end = date.fromisoformat(current.date)
    start = _years_before(end, WINDOW_YEARS).isoformat()
    window = [p for p in points if p.date >= start]
    fields: dict[str, object] = {
        "window_start": window[0].date,
        "window_end": current.date,
        "window_count": len(window),
    }
    reaches_back = window[0].date <= _years_before(end, MIN_YEARS).isoformat()
    if not reaches_back or len(window) < MIN_OBSERVATIONS:
        fields["range_unknown"] = (
            f"needs at least {MIN_YEARS} years and {MIN_OBSERVATIONS} values; "
            f"have {len(window)} from {window[0].date} to {current.date}"
        )
        return fields

    values = [p.value for p in window]
    below = sum(value < current.value for value in values)
    equal = sum(value == current.value for value in values)
    fields["percentile"] = (below + equal / 2) / len(values) * 100.0
    fields["low"] = min(values)
    fields["high"] = max(values)
    return fields


def _month_number(iso_date: str) -> int:
    return int(iso_date[:4]) * 12 + int(iso_date[5:7])


def _years_before(day: date, years: int) -> date:
    try:
        return day.replace(year=day.year - years)
    except ValueError:  # 29 February
        return day.replace(year=day.year - years, day=28)
