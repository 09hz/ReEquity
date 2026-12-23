"""The one Treasury fetch path: Fiscal Data, not the yield-curve XML.

bd ReEquity-liz.11 slice B.

The choice, stated once
-----------------------
Treasury publishes two things this app could read: the Fiscal Data JSON API at
``api.fiscaldata.treasury.gov`` and the daily yield-curve XML at
``home.treasury.gov``. THIS MODULE IMPLEMENTS FISCAL DATA ONLY, deliberately,
because half-wiring both is how this repo ends up with two implementations of
one concept (AGENTS.md rule 6). Three reasons it is the right one of the two:

* It is the endpoint ReEquity already names. ``official_source_resolvers``
  hands the model Fiscal Data URLs and the Treasury descriptor's links point at
  Fiscal Data datasets; the yield-curve XML appears nowhere in this repo.
* It is JSON with a documented pagination envelope and a ``labels`` map, so the
  series title comes from the response instead of a hard-coded table.
* The market yield curve is already available through FRED's DGS series, which
  slice A wired. A second path to the same numbers would be the duplication,
  not a gap.

If the yield-curve XML is ever wanted, it belongs here as another endpoint in
``KNOWN_ENDPOINTS``, not as a second module.

Series identity
---------------
A Fiscal Data series is an endpoint plus ONE field of it, because an endpoint
is a table with many numeric columns. The id is ``endpoint:field``::

    fetch_treasury_series("v2/accounting/od/debt_to_penny:tot_pub_debt_out_amt")
    fetch_treasury_series("debt_to_penny")          # a KNOWN_ENDPOINTS alias

Rows per date
-------------
Some endpoints publish several rows per ``record_date`` -- ``avg_interest_rates``
has one per security type -- and ``EconomicSeries`` refuses duplicate dates.
That is NOT collapsed silently to the last row, because "the average interest
rate" and "the average rate on 30-year bonds" are different series and picking
one by row order would be a guess. It raises ``TreasurySeriesError`` naming the
date, and ``filters=`` narrows the query the way the API's own ``filter``
parameter does.
"""

from __future__ import annotations

import re
from datetime import datetime, timezone
from typing import Any
from urllib.parse import urlencode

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

API_ROOT = "https://api.fiscaldata.treasury.gov/services/api/fiscal_service/"
DATASET_PAGE_URL = "https://fiscaldata.treasury.gov/datasets/"

DATE_FIELD = "record_date"
PAGE_SIZE = 10000
#: A hard stop on pagination. At 10000 rows a page this covers every endpoint's
#: full history several times over; it exists so a malformed page count cannot
#: loop forever.
MAX_PAGES = 20

#: Short aliases for the endpoints ReEquity already references, each with the
#: field a caller almost certainly means. An alias is a convenience, never a
#: restriction: any ``endpoint:field`` pair works without being listed here.
KNOWN_ENDPOINTS: dict[str, dict[str, str]] = {
    "debt_to_penny": {
        "endpoint": "v2/accounting/od/debt_to_penny",
        "field": "tot_pub_debt_out_amt",
        "dataset": "debt-to-the-penny",
    },
    "avg_interest_rates": {
        "endpoint": "v2/accounting/od/avg_interest_rates",
        "field": "avg_interest_rate_amt",
        "dataset": "average-interest-rates-on-u-s-treasury-securities",
    },
}

_FIELD_PATTERN = re.compile(r"^[a-z0-9_]+$")
_ENDPOINT_PATTERN = re.compile(r"^v\d+/[a-z0-9_/]+$")

_CACHE: SeriesCache[tuple[str, str, str], tuple[tuple[Observation, ...], dict[str, str]]] = (
    SeriesCache(CACHE_MAX_ENTRIES)
)


class TreasurySeriesError(SeriesFetchError):
    """Treasury Fiscal Data returned nothing usable for a series."""


def clear_treasury_cache() -> None:
    """Drop every cached endpoint. For tests and for an explicit refresh."""
    _CACHE.clear()


def fetch_treasury_series(
    series_id: str,
    *,
    limit: int | None = None,
    filters: str = "",
    timeout_seconds: float = DEFAULT_TIMEOUT_SECONDS,
    cache_ttl_seconds: float = DEFAULT_CACHE_TTL_SECONDS,
) -> EconomicSeries:
    """One Fiscal Data field as a series, observations ascending by date.

    ``limit=n`` returns the LAST n observations, still ascending. ``filters``
    is passed through as the API's ``filter`` parameter, e.g.
    ``"security_desc:eq:Treasury Notes"``.

    Raises ``TreasurySeriesError`` when the endpoint answers with something
    other than JSON (a wrong endpoint path returns the text ``Not Found``),
    when the field is absent from every row, when no row carries a numeric
    value, or when one date carries more than one value -- see the module
    docstring on that last one.
    """
    endpoint, field, dataset = _resolve(series_id)
    bound = _limit(limit)

    observations, metadata = _observations(
        endpoint,
        field,
        filters=str(filters or "").strip(),
        timeout_seconds=timeout_seconds,
        cache_ttl_seconds=cache_ttl_seconds,
    )
    if bound is not None:
        observations = observations[-bound:]

    return EconomicSeries(
        source="Treasury Fiscal Data",
        series_id=f"{endpoint}:{field}",
        title=metadata.get("title", ""),
        units=metadata.get("units", ""),
        seasonal_adjustment="",
        frequency=frequency_from_dates(item.date for item in observations),
        observations=observations,
        source_url=f"{DATASET_PAGE_URL}{dataset}/" if dataset else API_ROOT + endpoint,
        retrieved_at=_now_iso(),
        revision_basis=REVISED_LATEST,
    )


# --------------------------------------------------------------------------
# transport
# --------------------------------------------------------------------------

def _observations(
    endpoint: str,
    field: str,
    *,
    filters: str,
    timeout_seconds: float,
    cache_ttl_seconds: float,
) -> tuple[tuple[Observation, ...], dict[str, str]]:
    ttl = float(cache_ttl_seconds or 0)
    key = (endpoint, field, filters)
    cached = _CACHE.get(key, ttl_seconds=ttl)
    if cached is not None:
        return cached

    rows: list[dict[str, Any]] = []
    labels: dict[str, Any] = {}
    page = 1
    while page <= MAX_PAGES:
        payload = _read_page(
            endpoint, field, filters=filters, page=page, timeout_seconds=timeout_seconds
        )
        data = payload.get("data")
        if isinstance(data, list):
            rows.extend(row for row in data if isinstance(row, dict))
        meta = payload.get("meta")
        meta = meta if isinstance(meta, dict) else {}
        if not labels and isinstance(meta.get("labels"), dict):
            labels = meta["labels"]
        total_pages = _int_or_none(meta.get("total-pages")) or 1
        if page >= total_pages:
            break
        page += 1

    if rows and not any(field in row for row in rows):
        raise TreasurySeriesError(
            f"Treasury endpoint {endpoint} has no field named {field!r}; "
            f"it returned {sorted(rows[0])}."
        )

    observations = _parse_rows(rows, field, endpoint=endpoint)
    if not observations:
        raise TreasurySeriesError(
            f"No numeric Treasury observations returned for {endpoint}:{field}."
        )

    metadata = {
        "title": _clean(labels.get(field)),
        "units": "",
    }
    result = (observations, metadata)
    _CACHE.put(key, result, ttl_seconds=ttl)
    return result


def _read_page(
    endpoint: str, field: str, *, filters: str, page: int, timeout_seconds: float
) -> dict[str, Any]:
    params = {
        "fields": f"{DATE_FIELD},{field}",
        "sort": DATE_FIELD,
        "page[size]": str(PAGE_SIZE),
        "page[number]": str(page),
    }
    if filters:
        params["filter"] = filters
    text = read_url(
        API_ROOT + endpoint + "?" + urlencode(params),
        accept="application/json",
        timeout_seconds=timeout_seconds,
    )
    payload = json_payload(text, source="Treasury Fiscal Data", error=TreasurySeriesError)
    if not isinstance(payload, dict):
        raise TreasurySeriesError(
            f"Treasury returned {type(payload).__name__}, not an object, for {endpoint}."
        )
    if payload.get("error"):
        raise TreasurySeriesError(f"Treasury rejected {endpoint}: {_clean(payload['error'])}")
    return payload


# --------------------------------------------------------------------------
# parsing
# --------------------------------------------------------------------------

def _parse_rows(
    rows: list[dict[str, Any]], field: str, *, endpoint: str
) -> tuple[Observation, ...]:
    """Fiscal Data rows to ascending observations, refusing an ambiguous date."""
    parsed: list[Observation] = []
    by_date: dict[str, float] = {}
    for row in rows:
        date_text = _clean(row.get(DATE_FIELD))
        value = _float_or_none(row.get(field))
        if not date_text or value is None or not _is_iso_date(date_text):
            continue
        if date_text in by_date and by_date[date_text] != value:
            raise TreasurySeriesError(
                f"Treasury endpoint {endpoint} returns more than one {field!r} for "
                f"{date_text} ({by_date[date_text]} and {value}). That is a table of "
                "several series, not one; narrow it with filters=, e.g. "
                "filters='security_desc:eq:Treasury Notes'."
            )
        by_date[date_text] = value
        parsed.append(Observation(date=date_text, value=value))
    return ascending(parsed)


# --------------------------------------------------------------------------
# helpers
# --------------------------------------------------------------------------

def _resolve(series_id: str) -> tuple[str, str, str]:
    """``(endpoint, field, dataset_slug)`` from an alias or an ``endpoint:field``.

    The endpoint and field are validated against a character class rather than
    being interpolated as given: they land in a URL PATH, where a stray
    ``../`` would silently retarget the request at another endpoint.
    """
    text = str(series_id or "").strip()
    if not text:
        raise ValueError("Missing Treasury series id.")

    alias = KNOWN_ENDPOINTS.get(text.lower())
    if alias:
        return alias["endpoint"], alias["field"], alias.get("dataset", "")

    endpoint, separator, field = text.partition(":")
    endpoint = endpoint.strip().strip("/").lower()
    field = field.strip().lower()
    if not separator or not field:
        raise ValueError(
            f"Treasury id {series_id!r} must be 'endpoint:field', e.g. "
            "'v2/accounting/od/debt_to_penny:tot_pub_debt_out_amt', or one of "
            f"{sorted(KNOWN_ENDPOINTS)}"
        )
    if not _ENDPOINT_PATTERN.match(endpoint):
        raise ValueError(
            f"Treasury endpoint {endpoint!r} is not a 'vN/path/to/endpoint' path."
        )
    if not _FIELD_PATTERN.match(field):
        raise ValueError(f"Treasury field {field!r} is not a plain field name.")

    dataset = ""
    for known in KNOWN_ENDPOINTS.values():
        if known["endpoint"] == endpoint:
            dataset = known.get("dataset", "")
    return endpoint, field, dataset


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
    text = str(value).strip().replace(",", "")
    if not text or text in {"null", "-", "."}:
        return None
    try:
        return float(text)
    except ValueError:
        return None


def _is_iso_date(text: str) -> bool:
    try:
        datetime.strptime(text, "%Y-%m-%d")
    except ValueError:
        return False
    return True


def _now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()
