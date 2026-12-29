"""Source-aware recency weighting for research evidence.

"Current economic trends" is a freshness requirement, yet the evidence ranker
used to score only topical match and authority: a 2019 FRED vintage and this
morning's print were interchangeable. Age has to be judged per source family,
because one global half-life is wrong for all of them -- a time series follows
its release calendar, a filing its reporting cycle, news decays in days, and a
scholarly paper barely decays at all (bd ReEquity-liz.2).

Each family gets a grace period during which evidence counts as fully current,
then an exponential decay with a family-specific half-life. An undated item
scores 0.0: it cannot claim to be current.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime

_YEAR_MONTH = re.compile(r"^(\d{4})-(\d{1,2})$")
_YEAR = re.compile(r"^(\d{4})$")


def parse_published_at(text: object) -> datetime | None:
    """Parse a published/observation date to an aware UTC datetime, or None.

    Accepts ISO dates and datetimes ("Z", offset, or naive taken as UTC),
    RFC 822 dates, "YYYY-MM" (first of the month) and "YYYY" (January 1).
    Anything else is None -- never "now".
    """
    if text is None:
        return None
    value = str(text).strip()
    if not value:
        return None

    parsed: datetime | None = None
    match = _YEAR_MONTH.match(value)
    if match:
        try:
            parsed = datetime(int(match.group(1)), int(match.group(2)), 1)
        except ValueError:
            return None
    elif _YEAR.match(value):
        parsed = datetime(int(value), 1, 1)
    else:
        iso = value[:-1] + "+00:00" if value.endswith(("Z", "z")) else value
        try:
            parsed = datetime.fromisoformat(iso)
        except ValueError:
            try:
                parsed = parsedate_to_datetime(value)
            except (TypeError, ValueError, IndexError):
                return None
    if parsed is None:
        return None
    if parsed.tzinfo is None:
        return parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


@dataclass(frozen=True)
class RecencyProfile:
    name: str
    grace_days: float
    half_life_days: float


SCHOLARLY = RecencyProfile("scholarly", grace_days=3 * 365, half_life_days=10 * 365)
FILING = RecencyProfile("filing", grace_days=100, half_life_days=180)
OFFICIAL_RELEASE = RecencyProfile("official_release", grace_days=7, half_life_days=30)
NEWS = RecencyProfile("news", grace_days=1, half_life_days=3)

# Matched by case-insensitive prefix: FRED states frequencies as e.g.
# "Weekly, Ending Friday" or "Monthly".
_SERIES_PROFILES: tuple[tuple[str, RecencyProfile], ...] = (
    ("daily", RecencyProfile("series_daily", grace_days=5, half_life_days=7)),
    ("weekly", RecencyProfile("series_weekly", grace_days=14, half_life_days=14)),
    ("biweekly", RecencyProfile("series_biweekly", grace_days=21, half_life_days=14)),
    ("monthly", RecencyProfile("series_monthly", grace_days=75, half_life_days=31)),
    ("quarterly", RecencyProfile("series_quarterly", grace_days=150, half_life_days=92)),
    ("semiannual", RecencyProfile("series_semiannual", grace_days=250, half_life_days=182)),
    ("annual", RecencyProfile("series_annual", grace_days=500, half_life_days=365)),
)
_SERIES_DEFAULT = dict(_SERIES_PROFILES)["monthly"]
# The series layer's own codes (EconomicSeries.frequency). Without these an
# annual "A" fell through to the monthly default, and a current World Bank
# print weighed 0.0 (bd ReEquity-liz.12.4).
_FREQUENCY_CODES = {"d": "daily", "w": "weekly", "m": "monthly", "q": "quarterly", "a": "annual"}


def _series_profile(frequency: str) -> RecencyProfile | None:
    freq = str(frequency or "").strip().lower()
    freq = _FREQUENCY_CODES.get(freq, freq)
    for prefix, profile in _SERIES_PROFILES:
        if freq.startswith(prefix):
            return profile
    return None


def recency_profile(
    *,
    source_type: str = "",
    kind: str = "",
    frequency: str = "",
    series_id: str = "",
) -> RecencyProfile:
    """Pick the recency profile for one evidence item.

    Precedence: scholarly work, time series, filing, official release, news.
    A series with no or an unrecognised frequency is treated as monthly.
    """
    if str(kind or "").strip().lower() == "scholarly_work":
        return SCHOLARLY
    series = _series_profile(frequency)
    if series is not None:
        return series
    if str(series_id or "").strip():
        return _SERIES_DEFAULT
    source = str(source_type or "").strip().lower()
    if source == "filing":
        return FILING
    if source == "official":
        return OFFICIAL_RELEASE
    return NEWS


def recency_weight(published_at: str, profile: RecencyProfile, *, now: datetime | None = None) -> float:
    """Freshness weight in [0, 1]: 1.0 within the grace period, then halving
    every ``half_life_days``. Unparseable or empty dates weigh 0.0."""
    published = parse_published_at(published_at)
    if published is None:
        return 0.0
    now = now or datetime.now(timezone.utc)
    if now.tzinfo is None:
        now = now.replace(tzinfo=timezone.utc)
    age_days = max(0.0, (now - published).total_seconds() / 86400.0)
    if age_days <= profile.grace_days:
        return 1.0
    return 0.5 ** ((age_days - profile.grace_days) / profile.half_life_days)
