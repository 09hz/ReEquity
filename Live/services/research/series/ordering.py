"""Sorting at the boundary and reading a frequency off dates, once.

bd ReEquity-liz.11 slice B. Every source in this package answers in its own
order -- FRED's graph CSV ascends, BLS answers newest-first, the World Bank
answers newest-first, Treasury answers in whatever ``sort`` asked for -- and
``EconomicSeries`` refuses anything but ascending with no duplicate dates. So
every fetcher needs the same two steps, and by slice B's second fetcher that
was already two copies of each. One concept, one implementation (AGENTS.md
rule 6).

``ascending`` is the only place in this package that sorts observations, and
``frequency_from_dates`` the only place that infers a frequency. Both are
deliberately total: they never raise, because a fetcher's job is to hand the
model something valid and the model's job is to reject what is not.
"""

from __future__ import annotations

from datetime import datetime
from typing import Iterable

from .models import Observation

#: Month spacing to this layer's frequency vocabulary. Anything else -- a
#: semiannual series, a ragged one, a single observation -- is "" rather than a
#: neighbouring frequency, because ``transforms.yoy`` reads this value to pick
#: its lag and a wrong lag silently compares the wrong two observations.
_MONTH_GAP_FREQUENCY = {1: "M", 3: "Q", 12: "A"}


def ascending(observations: Iterable[Observation]) -> tuple[Observation, ...]:
    """Observations sorted ascending by date with duplicate dates collapsed.

    The LAST row wins a duplicate. Sources repeat a date when a figure is
    revised within one response, and the later row is the revision -- which
    matches ``revision_basis = REVISED_LATEST``, the only basis this slice
    produces.
    """
    ordered = sorted(observations, key=lambda item: item.date)
    collapsed: list[Observation] = []
    for item in ordered:
        if collapsed and collapsed[-1].date == item.date:
            collapsed[-1] = item
            continue
        collapsed.append(item)
    return tuple(collapsed)


def frequency_from_dates(dates: Iterable[str]) -> str:
    """A frequency inferred from the spacing of ISO dates, or "" if unclear.

    Used by the sources that do not state a frequency in their observation
    payload at all (BLS keyless, the World Bank, Treasury Fiscal Data). Daily
    and weekly spacing is read off day counts; monthly, quarterly and annual
    off month counts, so a month's varying length cannot turn a monthly series
    into an unknown one.
    """
    parsed: list[datetime] = []
    for date in dates:
        try:
            parsed.append(datetime.strptime(date, "%Y-%m-%d"))
        except ValueError:
            return ""
    if len(parsed) < 2:
        return ""

    day_gaps = {(later - earlier).days for earlier, later in zip(parsed, parsed[1:])}
    if day_gaps == {1}:
        return "D"
    if day_gaps == {7}:
        return "W"
    #: Business-daily data skips weekends, so a daily series shows 1 and 3 day
    #: gaps and nothing longer. Treasury's daily debt figures are exactly this.
    if day_gaps and day_gaps <= {1, 2, 3, 4}:
        return "D"

    month_gaps = {
        (later.year * 12 + later.month) - (earlier.year * 12 + earlier.month)
        for earlier, later in zip(parsed, parsed[1:])
    }
    if len(month_gaps) == 1:
        return _MONTH_GAP_FREQUENCY.get(month_gaps.pop(), "")
    return ""
