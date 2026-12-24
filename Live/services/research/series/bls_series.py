"""The one BLS timeseries fetch path in ReEquity (bd ReEquity-liz.11 slice B).

It replaces the transport inside ``bls_newsroom_adapter._fetch_bls_series``,
which posted to the same ``api.bls.gov`` v2 endpoint with the same payload and
then hand-rolled its own sort, its own period-to-date spelling and its own
"latest value" indexing. That adapter now builds its Newsroom cards from
``EconomicSeries`` objects this module returns, so there is one BLS parser and
one definition of which observation is the latest.

Keyless first
-------------
The v2 endpoint serves anonymous callers at a low daily quota; a free
registration key raises it and is the ONLY way to get series catalog metadata
(title, units) back. A stock ReEquity install has no key, so the observations
must not depend on one -- same guarantee ``fred_series`` makes. Set
``BLS_API_KEY`` to use a key. With no key, ``KNOWN_SERIES`` below supplies
titles and units for the handful of series this app actually charts, and
anything else comes back with empty metadata rather than a lie.

Batching matters here, unusually
--------------------------------
Keyless callers get about 25 requests a DAY, and one request may carry 25
series. Fetching six series one at a time would burn a quarter of the daily
budget to do what one request does, which is why ``fetch_bls_series_batch``
exists and why the Newsroom adapter calls it rather than looping over
``fetch_bls_series``. It is not a second fetch path: both end in
``_fetch_payload``.

Dates
-----
BLS reports a year plus a period code, not a date. A period becomes the date of
its FIRST day -- ``2025 M03`` is ``2025-03-01``, ``2025 Q02`` is ``2025-04-01``
-- which is the convention FRED already publishes and therefore the one that
lets ``align`` put a BLS series and a FRED series on one axis. ``M13`` and
``S03`` are annual averages BLS mixes into monthly and semiannual data; they
are dropped, because keeping them would put two observations on January 1st and
the ascending-no-duplicates invariant would (correctly) reject the series.
"""

from __future__ import annotations

import json
import re
from datetime import datetime, timezone
from typing import Any

from services.net import http_client

from .models import REVISED_LATEST, EconomicSeries, Observation
from .ordering import ascending, frequency_from_dates
from .transport import (
    CACHE_MAX_ENTRIES,
    DEFAULT_CACHE_TTL_SECONDS,
    DEFAULT_TIMEOUT_SECONDS,
    SeriesCache,
    SeriesFetchError,
    json_payload,
    probe_url,
    read_url,
)

BLS_API_URL = "https://api.bls.gov/publicAPI/v2/timeseries/data/"
SERIES_PAGE_URL = "https://data.bls.gov/timeseries/{series_id}"

#: v2 accepts at most 20 years per request and 25 series per request.
MAX_YEARS_PER_REQUEST = 20
MAX_SERIES_PER_REQUEST = 25

#: Titles and units for the series this app charts, for the keyless path. Moved
#: here from ``bls_newsroom_adapter`` so there is one place that knows what
#: CUSR0000SA0 is called, rather than one per consumer.
KNOWN_SERIES: dict[str, dict[str, str]] = {
    "CUSR0000SA0": {
        "title": "Consumer Price Index for All Urban Consumers: All Items in U.S. City Average",
        "category": "inflation",
        "unit": "Index 1982-1984=100",
        "frequency": "Monthly",
    },
    "CUSR0000SA0L1E": {
        "title": "Consumer Price Index for All Urban Consumers: All Items Less Food and Energy",
        "category": "inflation",
        "unit": "Index 1982-1984=100",
        "frequency": "Monthly",
    },
    "WPUFD4": {
        "title": "Producer Price Index by Commodity: Final Demand",
        "category": "producer_prices",
        "unit": "Index",
        "frequency": "Monthly",
    },
    "LNS14000000": {
        "title": "Unemployment Rate",
        "category": "labor",
        "unit": "Percent",
        "frequency": "Monthly",
    },
    "CES0000000001": {
        "title": "All Employees, Total Nonfarm",
        "category": "labor",
        "unit": "Thousands of persons",
        "frequency": "Monthly",
    },
    "CES0500000003": {
        "title": "Average Hourly Earnings of All Employees, Total Private",
        "category": "wages",
        "unit": "Dollars per hour",
        "frequency": "Monthly",
    },
}

#: Annual-average rows BLS mixes into periodic data. Dropped -- see docstring.
_AGGREGATE_PERIODS = frozenset({"M13", "S03"})

_PERIOD_PATTERN = re.compile(r"^([MQAS])(\d{2})$")

_CACHE: SeriesCache[tuple[str, int, int], dict[str, Any]] = SeriesCache(CACHE_MAX_ENTRIES)


class BlsSeriesError(SeriesFetchError):
    """BLS returned nothing usable for a series."""


def probe_bls(api_key: str, *, timeout_seconds: float) -> http_client.HttpResponse:
    """One series over the shortest useful window, for the health check.

    The v2 timeseries call is how a registration key is presented. It costs one
    query of the daily quota. POST keeps the key out of the URL.
    """
    year = datetime.now(timezone.utc).year
    body = {"seriesid": ["LNS14000000"], "startyear": str(year - 1), "endyear": str(year)}
    if api_key:
        body["registrationkey"] = api_key
    return probe_url(
        BLS_API_URL,
        timeout_seconds=timeout_seconds,
        data=json.dumps(body).encode("utf-8"),
        content_type="application/json",
    )


def clear_bls_cache() -> None:
    """Drop every cached BLS response. For tests and for an explicit refresh."""
    _CACHE.clear()


def fetch_bls_series(
    series_id: str,
    *,
    limit: int | None = None,
    start_year: int | None = None,
    end_year: int | None = None,
    timeout_seconds: float = DEFAULT_TIMEOUT_SECONDS,
    api_key: str = "",
    cache_ttl_seconds: float = DEFAULT_CACHE_TTL_SECONDS,
) -> EconomicSeries:
    """One BLS series, observations ALWAYS ascending by date.

    ``limit=n`` returns the LAST n observations, still ascending -- BLS answers
    newest-first and that order is an artefact of its transport, not a contract.

    Raises ``BlsSeriesError`` when BLS reports a failed request (including the
    keyless daily quota being spent, which is a normal and very catchable
    condition) or returns no numeric observations.
    """
    normalized = _normalize(series_id)
    series = fetch_bls_series_batch(
        [normalized],
        limit=limit,
        start_year=start_year,
        end_year=end_year,
        timeout_seconds=timeout_seconds,
        api_key=api_key,
        cache_ttl_seconds=cache_ttl_seconds,
    )
    found = series.get(normalized)
    if found is None:
        raise BlsSeriesError(f"BLS returned no series named {normalized}.")
    return found


def fetch_bls_series_batch(
    series_ids: list[str],
    *,
    limit: int | None = None,
    start_year: int | None = None,
    end_year: int | None = None,
    timeout_seconds: float = DEFAULT_TIMEOUT_SECONDS,
    api_key: str = "",
    cache_ttl_seconds: float = DEFAULT_CACHE_TTL_SECONDS,
) -> dict[str, EconomicSeries]:
    """Up to 25 BLS series in ONE request, keyed by series id.

    Series that come back with no numeric observations are OMITTED from the
    result rather than returned empty, so a caller cannot mistake "BLS has
    nothing for this" for "the value is zero". A wholly failed request still
    raises, because that is a different fact.
    """
    normalized = []
    for raw in series_ids:
        candidate = _normalize(raw)
        if candidate and candidate not in normalized:
            normalized.append(candidate)
    if not normalized:
        raise ValueError("Missing BLS series ids.")
    if len(normalized) > MAX_SERIES_PER_REQUEST:
        raise ValueError(
            f"BLS accepts at most {MAX_SERIES_PER_REQUEST} series per request, got {len(normalized)}."
        )

    bound = _limit(limit)
    end = int(end_year or datetime.now(timezone.utc).year)
    start = int(start_year) if start_year else end - 9
    if start > end:
        raise ValueError(f"start_year {start} is after end_year {end}.")
    if end - start + 1 > MAX_YEARS_PER_REQUEST:
        raise ValueError(
            f"BLS accepts at most {MAX_YEARS_PER_REQUEST} years per request, got {end - start + 1}."
        )

    retrieved_at = _now_iso()
    ttl = float(cache_ttl_seconds or 0)
    rows_by_id: dict[str, dict[str, Any]] = {}
    missing: list[str] = []
    for series_id in normalized:
        cached = _CACHE.get((series_id, start, end), ttl_seconds=ttl)
        if cached is None:
            missing.append(series_id)
        else:
            rows_by_id[series_id] = cached
    if missing:
        rows_by_id.update(
            _fetch_payload(
                missing,
                start_year=start,
                end_year=end,
                timeout_seconds=timeout_seconds,
                api_key=api_key,
                cache_ttl_seconds=ttl,
            )
        )

    output: dict[str, EconomicSeries] = {}
    for series_id in normalized:
        rows = rows_by_id.get(series_id) or {}
        observations = _parse_observations(rows.get("data") or [])
        if not observations:
            continue
        if bound is not None:
            observations = observations[-bound:]
        output[series_id] = _build_series(
            series_id,
            observations=tuple(observations),
            catalog=rows.get("catalog") or {},
            retrieved_at=retrieved_at,
        )
    return output


# --------------------------------------------------------------------------
# transport
# --------------------------------------------------------------------------

def _fetch_payload(
    series_ids: list[str],
    *,
    start_year: int,
    end_year: int,
    timeout_seconds: float,
    api_key: str,
    cache_ttl_seconds: float,
) -> dict[str, dict[str, Any]]:
    """ONE request for every id given, whatever the cache is doing.

    The caller resolves the cache before calling this, so the "a batch is one
    request" guarantee holds even with caching switched off -- it did not in
    the first draft of this module, and ``test_a_batch_of_series_travels_in_one_request``
    is what caught it.

    Each series in the response is then cached individually, so a later ask for
    one of them costs nothing: two callers with overlapping sets would
    otherwise spend two of a daily 25.
    """
    ttl = float(cache_ttl_seconds or 0)
    key = str(api_key or "").strip()
    request_body: dict[str, Any] = {
        "seriesid": list(series_ids),
        "startyear": str(start_year),
        "endyear": str(end_year),
    }
    if key:
        request_body["registrationkey"] = key
        request_body["catalog"] = True

    text = read_url(
        BLS_API_URL,
        accept="application/json",
        timeout_seconds=timeout_seconds,
        data=json.dumps(request_body).encode("utf-8"),
        content_type="application/json",
    )
    payload = json_payload(text, source="BLS", error=BlsSeriesError)
    if not isinstance(payload, dict):
        raise BlsSeriesError(f"BLS returned {type(payload).__name__}, not an object.")

    status = str(payload.get("status") or "")
    if status and status.upper() != "REQUEST_SUCCEEDED":
        message = "; ".join(str(item) for item in payload.get("message") or []) or status
        raise BlsSeriesError(f"BLS request failed: {message}")

    rows = ((payload.get("Results") or {}).get("series") or [])
    if not isinstance(rows, list):
        rows = []

    by_id: dict[str, dict[str, Any]] = {}
    for row in rows:
        if not isinstance(row, dict):
            continue
        found = _normalize(row.get("seriesID"))
        if not found:
            continue
        by_id[found] = row
        _CACHE.put((found, start_year, end_year), row, ttl_seconds=ttl)
    return by_id


# --------------------------------------------------------------------------
# parsing
# --------------------------------------------------------------------------

def _parse_observations(data: Any) -> list[Observation]:
    """BLS year+period rows to ascending observations, duplicates collapsed."""
    rows: list[Observation] = []
    if not isinstance(data, list):
        return rows
    for row in data:
        if not isinstance(row, dict):
            continue
        date_text = _period_to_date(row.get("year"), row.get("period"))
        value = _float_or_none(row.get("value"))
        if not date_text or value is None:
            continue
        rows.append(Observation(date=date_text, value=value))

    return list(ascending(rows))


def _period_to_date(year: Any, period: Any) -> str:
    """``("2025", "M03")`` to ``"2025-03-01"``. Unmappable periods give ""."""
    year_text = str(year or "").strip()
    if not re.match(r"^\d{4}$", year_text):
        return ""
    code = str(period or "").strip().upper()
    if code in _AGGREGATE_PERIODS:
        return ""
    match = _PERIOD_PATTERN.match(code)
    if not match:
        return ""
    prefix, number_text = match.group(1), match.group(2)
    number = int(number_text)
    if prefix == "M":
        month = number
    elif prefix == "Q":
        month = (number - 1) * 3 + 1
    elif prefix == "S":
        month = (number - 1) * 6 + 1
    else:
        month = 1
    if not 1 <= month <= 12:
        return ""
    return f"{year_text}-{month:02d}-01"


def _build_series(
    series_id: str,
    *,
    observations: tuple[Observation, ...],
    catalog: dict[str, Any],
    retrieved_at: str,
) -> EconomicSeries:
    known = KNOWN_SERIES.get(series_id, {})
    title = _clean(catalog.get("series_title")) or known.get("title", "")
    units = _clean(catalog.get("measure_data_type")) or known.get("unit", "")
    adjustment = _clean(catalog.get("seasonality"))
    return EconomicSeries(
        source="BLS",
        series_id=series_id,
        title=title,
        units=units,
        seasonal_adjustment=adjustment,
        frequency=frequency_from_dates(item.date for item in observations),
        observations=observations,
        source_url=SERIES_PAGE_URL.format(series_id=series_id),
        retrieved_at=retrieved_at,
        revision_basis=REVISED_LATEST,
    )


# --------------------------------------------------------------------------
# helpers
# --------------------------------------------------------------------------

def _normalize(series_id: Any) -> str:
    return str(series_id or "").strip().upper()


def _limit(limit: int | None) -> int | None:
    if limit is None:
        return None
    bound = int(limit)
    if bound < 1:
        raise ValueError(f"limit must be at least 1 or None for full history, got {limit!r}")
    return bound


def _clean(value: Any) -> str:
    return " ".join(str(value or "").strip().split())


def _float_or_none(value: Any) -> float | None:
    text = str(value or "").strip().replace(",", "")
    if not text or text == "-":
        return None
    try:
        return float(text)
    except ValueError:
        return None


def _now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()
