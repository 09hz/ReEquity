"""Put series of different frequencies on one axis, honestly (bd ReEquity-liz.11).

The point of this module is a chart with monthly CPI and quarterly GDP on it.
There are two ways to get one and only one of them is data.

DOWNSAMPLING IS SUPPORTED. A monthly series aligned to quarterly takes the LAST
observation falling inside each quarter -- period-end, never an average and
never an interpolation -- and dates it at that observation's own date, so the
point on the chart is a real printed figure you can look up at the source.

UPSAMPLING IS REFUSED. Aligning quarterly GDP to a monthly axis would mean
inventing two of every three points. ``align`` raises ``ValueError`` rather
than forward-filling, because a forward-filled point is indistinguishable on a
chart from a release, and a reader comparing a "monthly GDP" line against
monthly CPI would be reading two months of fiction per quarter as evidence.
The honest answer is to align the FASTER series DOWN to the slower one, which
is what ``align_to_coarsest`` does for you.

That is the choice this module makes, stated here because the brief required
one of forward-fill-with-a-marker or refusal to be picked and documented:
**refusal**.
"""

from __future__ import annotations

from collections.abc import Sequence
from datetime import date

from .models import EconomicSeries, Observation

#: Coarseness order. A larger number is a longer period.
_RANK = {"D": 0, "W": 1, "M": 2, "Q": 3, "A": 4}


def align(series: Sequence[EconomicSeries], to: str) -> list[EconomicSeries]:
    """Every series in ``series``, downsampled to frequency ``to``.

    A series already at ``to`` is returned unchanged. A series COARSER than
    ``to`` raises: see the module docstring.
    """
    target = str(to or "").strip().upper()
    if target not in _RANK:
        raise ValueError(f"align target must be one of {sorted(_RANK, key=_RANK.get)}, got {to!r}")
    return [_align_one(item, target) for item in series]


def align_to_coarsest(series: Sequence[EconomicSeries]) -> tuple[list[EconomicSeries], str]:
    """Downsample everything to the coarsest frequency present.

    The only alignment that never invents a point, so it is the one a charting
    caller should reach for when it does not care which axis it gets.
    Returns the aligned series and the frequency chosen.
    """
    items = list(series)
    if not items:
        return [], ""
    unknown = [item.series_id for item in items if item.frequency not in _RANK]
    if unknown:
        raise ValueError(
            "cannot align series whose frequency is unknown: " + ", ".join(sorted(unknown))
        )
    target = max((item.frequency for item in items), key=lambda freq: _RANK[freq])
    return align(items, target), target


def _align_one(item: EconomicSeries, target: str) -> EconomicSeries:
    if item.frequency not in _RANK:
        raise ValueError(
            f"{item.series_id or 'series'}: cannot align a series with an unknown frequency; "
            "fetch its metadata first"
        )
    if item.frequency == target:
        return item
    if _RANK[item.frequency] > _RANK[target]:
        raise ValueError(
            f"{item.series_id or 'series'}: refusing to upsample {item.frequency} to {target}. "
            "That would invent observations the source never published. Align the faster "
            "series down instead (see align_to_coarsest)."
        )

    buckets: dict[tuple, Observation] = {}
    order: list[tuple] = []
    for observation in item.observations:
        key = _period_key(_parse(observation.date), target)
        if key not in buckets:
            order.append(key)
        buckets[key] = observation  # ascending input, so the last write is period-end
    return item.with_observations(
        tuple(buckets[key] for key in order),
        frequency=target,
    )


def _period_key(value: date, target: str) -> tuple:
    if target == "A":
        return (value.year,)
    if target == "Q":
        return (value.year, (value.month - 1) // 3)
    if target == "M":
        return (value.year, value.month)
    if target == "W":
        iso = value.isocalendar()
        return (iso[0], iso[1])
    return (value.year, value.month, value.day)


def _parse(text: str) -> date:
    return date.fromisoformat(text)
