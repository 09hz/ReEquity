"""The one World Bank indicator fetch path (bd ReEquity-liz.11 slice B).

Nothing in ReEquity fetched ``api.worldbank.org`` before this module -- the
World Bank descriptor was link-only -- so unlike BLS there was no ad-hoc
fetcher to fold in. A grep for the hostname and for the ``format=json`` /
``per_page`` query parameters across ``Live/`` found no other caller, and
``tests/test_one_economic_series_fetch_path.py`` now keeps it that way.

Series identity
---------------
A World Bank series is an (indicator, country) pair, not a single id, so this
module accepts both spellings:

* ``fetch_worldbank_series("NY.GDP.MKTP.CD", country="USA")``
* ``fetch_worldbank_series("USA/NY.GDP.MKTP.CD")``

The second exists because ``SeriesFetcher`` takes one positional id, which is
what the catalog descriptor hands it. ``country`` defaults to ``USA`` and
``EconomicSeries.series_id`` is always the combined ``COUNTRY/INDICATOR`` form,
so two countries' GDP can never collide in a cache or a chart legend.

Keyless, paginated, and newest-first
------------------------------------
No key, ever. The response is a two-element array: a metadata object with a
``pages`` count, then the rows. Rows arrive NEWEST FIRST, so they are sorted
ascending at this boundary -- see ``models`` for why that is an invariant here.
Pagination is followed to the end, capped, because an indicator with no rows
for a country returns a metadata object with ``total: 0`` and a null second
element rather than an error.

Dates
-----
Annual data gives a bare ``"2025"``, which becomes ``2025-01-01`` -- the first
day of the period, the same convention ``bls_series`` and FRED use, so an
annual World Bank series aligns with the rest. ``"2025Q3"`` and ``"2025M07"``
appear for the handful of higher-frequency indicators and map the same way.
"""

from __future__ import annotations

import re
from datetime import datetime, timezone
from typing import Any
from urllib.parse import quote, urlencode

from .models import REVISED_LATEST, EconomicSeries, Observation
from .ordering import ascending, frequency_from_dates
from .transport import (
    CACHE_MAX_ENTRIES,
    DEFAULT_CACHE_TTL_SECONDS,
    DEFAULT_TIMEOUT_SECONDS,
    SeriesCache,
    SeriesFetchError,
    json_payload,
    read_url,
)

API_URL = "https://api.worldbank.org/v2/country/{country}/indicator/{indicator}"
SERIES_PAGE_URL = "https://data.worldbank.org/indicator/{indicator}?locations={country}"

DEFAULT_COUNTRY = "USA"
PAGE_SIZE = 1000
#: A hard stop on pagination. At 1000 rows a page this is far more history than
#: any indicator has; it is here so a malformed ``pages`` count cannot loop.
MAX_PAGES = 10

_ANNUAL = re.compile(r"^(\d{4})$")
_QUARTERLY = re.compile(r"^(\d{4})Q([1-4])$")
_MONTHLY = re.compile(r"^(\d{4})M(\d{1,2})$")

_CACHE: SeriesCache[tuple[str, str], tuple[tuple[Observation, ...], dict[str, str]]] = SeriesCache(
    CACHE_MAX_ENTRIES
)


class WorldBankSeriesError(SeriesFetchError):
    """The World Bank returned nothing usable for an indicator."""


def clear_worldbank_cache() -> None:
    """Drop every cached indicator. For tests and for an explicit refresh."""
    _CACHE.clear()


def worldbank_series_id(country: str, indicator: str) -> str:
    """The combined ``COUNTRY/INDICATOR`` id that ``fetch_worldbank_series`` returns.

    The one place that spells it, so a comparison across countries asks for
    exactly the id the fetcher stamps on its result.
    """
    resolved_country, resolved_indicator = _split(indicator, country)
    return f"{resolved_country}/{resolved_indicator}"


def fetch_worldbank_series(
    series_id: str,
    *,
    country: str = "",
    limit: int | None = None,
    timeout_seconds: float = DEFAULT_TIMEOUT_SECONDS,
    cache_ttl_seconds: float = DEFAULT_CACHE_TTL_SECONDS,
) -> EconomicSeries:
    """One World Bank indicator for one country, ascending by date.

    ``limit=n`` returns the LAST n observations, still ascending; the API's own
    newest-first order is an artefact of its transport, not a contract.

    Raises ``WorldBankSeriesError`` when the API reports an error or returns no
    numeric observations for the pair -- which is the common case for a valid
    indicator that a given country simply does not report.
    """
    resolved_country, indicator = _split(series_id, country)
    bound = _limit(limit)

    observations, metadata = _observations(
        resolved_country,
        indicator,
        timeout_seconds=timeout_seconds,
        cache_ttl_seconds=cache_ttl_seconds,
    )
    if bound is not None:
        observations = observations[-bound:]

    return EconomicSeries(
        source="World Bank",
        series_id=worldbank_series_id(resolved_country, indicator),
        title=metadata.get("title", ""),
        units=metadata.get("units", ""),
        seasonal_adjustment="",
        frequency=metadata.get("frequency", ""),
        observations=observations,
        source_url=SERIES_PAGE_URL.format(indicator=indicator, country=resolved_country),
        retrieved_at=_now_iso(),
        revision_basis=REVISED_LATEST,
    )


# --------------------------------------------------------------------------
# transport
# --------------------------------------------------------------------------

def _observations(
    country: str,
    indicator: str,
    *,
    timeout_seconds: float,
    cache_ttl_seconds: float,
) -> tuple[tuple[Observation, ...], dict[str, str]]:
    ttl = float(cache_ttl_seconds or 0)
    key = (country, indicator)
    cached = _CACHE.get(key, ttl_seconds=ttl)
    if cached is not None:
        return cached

    rows: list[dict[str, Any]] = []
    metadata: dict[str, str] = {}
    page = 1
    while page <= MAX_PAGES:
        payload = _read_page(
            country, indicator, page=page, timeout_seconds=timeout_seconds
        )
        header, entries = _split_payload(payload, country, indicator)
        rows.extend(entries)
        if not metadata:
            metadata = _metadata(entries)
        pages = _int_or_none(header.get("pages")) or 1
        if page >= pages:
            break
        page += 1

    observations = _parse_rows(rows)
    if not observations:
        raise WorldBankSeriesError(
            f"No numeric World Bank observations returned for {indicator} in {country}."
        )
    metadata["frequency"] = frequency_from_dates(item.date for item in observations)
    result = (tuple(observations), metadata)
    _CACHE.put(key, result, ttl_seconds=ttl)
    return result


def _read_page(country: str, indicator: str, *, page: int, timeout_seconds: float) -> Any:
    query = urlencode({"format": "json", "per_page": str(PAGE_SIZE), "page": str(page)})
    url = (
        API_URL.format(country=quote(country, safe=""), indicator=quote(indicator, safe=""))
        + "?"
        + query
    )
    text = read_url(url, accept="application/json", timeout_seconds=timeout_seconds)
    return json_payload(text, source="World Bank", error=WorldBankSeriesError)


def _split_payload(
    payload: Any, country: str, indicator: str
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """The two-element ``[header, rows]`` array, or the API's own error.

    A bad indicator comes back as ``[{"message": [{"key": ..., "value": ...}]}]``
    -- a ONE-element array -- which is why the length is checked before the
    rows are read rather than after.
    """
    if isinstance(payload, dict) and payload.get("message"):
        raise WorldBankSeriesError(f"World Bank rejected {indicator}: {_message(payload)}")
    if not isinstance(payload, list) or not payload:
        raise WorldBankSeriesError(
            f"World Bank returned an unexpected payload for {indicator} in {country}."
        )
    header = payload[0] if isinstance(payload[0], dict) else {}
    if header.get("message"):
        raise WorldBankSeriesError(f"World Bank rejected {indicator}: {_message(header)}")
    if len(payload) < 2 or not isinstance(payload[1], list):
        return header, []
    return header, [row for row in payload[1] if isinstance(row, dict)]


def _message(payload: dict[str, Any]) -> str:
    messages = payload.get("message") or []
    parts = [
        _clean(item.get("value") or item.get("key"))
        for item in messages
        if isinstance(item, dict)
    ]
    return "; ".join(part for part in parts if part) or "no reason given"


# --------------------------------------------------------------------------
# parsing
# --------------------------------------------------------------------------

def _parse_rows(rows: list[dict[str, Any]]) -> list[Observation]:
    """Newest-first rows to ascending observations, duplicates collapsed."""
    parsed: list[Observation] = []
    for row in rows:
        date_text = _period_to_date(row.get("date"))
        value = _float_or_none(row.get("value"))
        if not date_text or value is None:
            continue
        parsed.append(Observation(date=date_text, value=value))

    return list(ascending(parsed))


def _period_to_date(period: Any) -> str:
    """``"2025"`` to ``"2025-01-01"``; also ``"2025Q3"`` and ``"2025M07"``."""
    text = str(period or "").strip().upper()
    annual = _ANNUAL.match(text)
    if annual:
        return f"{annual.group(1)}-01-01"
    quarterly = _QUARTERLY.match(text)
    if quarterly:
        month = (int(quarterly.group(2)) - 1) * 3 + 1
        return f"{quarterly.group(1)}-{month:02d}-01"
    monthly = _MONTHLY.match(text)
    if monthly:
        month = int(monthly.group(2))
        if 1 <= month <= 12:
            return f"{monthly.group(1)}-{month:02d}-01"
    return ""


def _metadata(rows: list[dict[str, Any]]) -> dict[str, str]:
    """Indicator name and unit off the first row that carries them.

    The World Bank repeats the indicator's name on every observation and
    usually leaves ``unit`` empty, so an empty units string here is the normal
    answer rather than a parse failure.
    """
    for row in rows:
        indicator = row.get("indicator")
        name = _clean(indicator.get("value")) if isinstance(indicator, dict) else ""
        if name:
            return {"title": name, "units": _clean(row.get("unit"))}
    return {}


# --------------------------------------------------------------------------
# helpers
# --------------------------------------------------------------------------

def _split(series_id: str, country: str) -> tuple[str, str]:
    """``("USA", "NY.GDP.MKTP.CD")`` from either accepted spelling."""
    text = str(series_id or "").strip()
    if not text:
        raise ValueError("Missing World Bank indicator id.")
    explicit = str(country or "").strip()
    if "/" in text:
        head, _, tail = text.partition("/")
        head, tail = head.strip(), tail.strip()
        if not head or not tail:
            raise ValueError(
                f"World Bank id {series_id!r} must be COUNTRY/INDICATOR, e.g. 'USA/NY.GDP.MKTP.CD'"
            )
        if explicit and explicit.upper() != head.upper():
            raise ValueError(
                f"World Bank id {series_id!r} names country {head!r} but country={country!r} was "
                "also passed; give one or the other, not two answers to the same question"
            )
        return head.upper(), tail.upper()
    return (explicit or DEFAULT_COUNTRY).upper(), text.upper()


def _limit(limit: int | None) -> int | None:
    if limit is None:
        return None
    bound = int(limit)
    if bound < 1:
        raise ValueError(f"limit must be at least 1 or None for full history, got {limit!r}")
    return bound


def _clean(value: Any) -> str:
    return " ".join(str(value or "").strip().split())


def _int_or_none(value: Any) -> int | None:
    try:
        return int(str(value).strip())
    except (TypeError, ValueError):
        return None


def _float_or_none(value: Any) -> float | None:
    if value is None:
        return None
    text = str(value).strip()
    if not text:
        return None
    try:
        return float(text)
    except ValueError:
        return None


def _now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()
