"""The one BEA NIPA fetch path (bd ReEquity-liz.11 slice B).

Nothing in ReEquity fetched ``apps.bea.gov`` before this module.
``official_source_resolvers.resolve_bea_sources`` BUILDS a BEA API URL and
hands it back as a candidate link for a human or a model to follow -- it never
opens it -- so there was no ad-hoc fetcher to fold in, only a URL builder that
stays a URL builder.

A key is required, and that is a FIRST-CLASS outcome
----------------------------------------------------
BEA has no keyless path at all: with no ``UserID`` the API answers 200 with
``Results.Error: "Invalid Request - Invalid API UserId."``. So unlike FRED and
BLS, this fetcher cannot degrade to "fewer features"; it can only degrade to a
clear refusal. It raises ``BeaSeriesError`` BEFORE sending anything when no key
is configured, which is deliberate:

* never a silent empty series -- an empty ``EconomicSeries`` charts as a blank
  panel and reads as "BEA has no data", which is false;
* never a crash -- ``BeaSeriesError`` is a ``SeriesFetchError`` is a
  ``RuntimeError``, the same class a caller already catches around FRED;
* never a pointless request -- sending a keyless call to a federal API to be
  told what this module already knows is rude traffic.

The key comes from the ``api_key`` argument, else the ``BEA_API_KEY``
environment variable read at CALL time. Not at import: ``http_identity``
records a call site that froze configuration at import and could never be
reconfigured afterwards.

Series identity
---------------
A BEA figure is a dataset, a table and a line within it, so the id is
``DATASET/TABLE/LINE``::

    fetch_bea_series("NIPA/T10101/1", frequency="Q")

``frequency`` is an argument rather than part of the id because the same table
line is published quarterly and annually and the caller chooses; it is passed
to BEA as given and is also what this module maps onto ``FREQUENCIES``.
"""

from __future__ import annotations

import os
import re
from datetime import datetime, timezone
from typing import Any
from urllib.parse import urlencode

from services.net import http_client

from .models import REVISED_LATEST, EconomicSeries, Observation
from .ordering import ascending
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

API_URL = "https://apps.bea.gov/api/data"
TABLE_PAGE_URL = "https://apps.bea.gov/iTable/?reqid=19&step=2"

#: The environment variable holding a BEA registration key. Read at call time.
API_KEY_ENV_VAR = "BEA_API_KEY"

#: BEA's frequency letters mapped onto this layer's vocabulary. ``M`` is
#: monthly, ``Q`` quarterly, ``A`` annual; anything else is "" so
#: ``transforms.yoy`` raises rather than guessing a lag.
_FREQUENCY_MAP = {"M": "M", "Q": "Q", "A": "A"}

#: ``2025Q3`` / ``2025M07`` / ``2025``. A period becomes the FIRST day of
#: itself, matching ``fred_series``, ``bls_series`` and ``worldbank_series``,
#: so a BEA series aligns with the rest on one axis.
_ANNUAL = re.compile(r"^(\d{4})$")
_QUARTERLY = re.compile(r"^(\d{4})Q([1-4])$")
_MONTHLY = re.compile(r"^(\d{4})M(\d{1,2})$")

_IDENTIFIER = re.compile(r"^[A-Za-z0-9._-]+$")

_CACHE: SeriesCache[tuple[str, str, str, str], tuple[tuple[Observation, ...], dict[str, str]]] = (
    SeriesCache(CACHE_MAX_ENTRIES)
)


class BeaSeriesError(SeriesFetchError):
    """BEA is unusable for a series -- no key configured, or it returned none."""


def probe_bea(api_key: str, *, timeout_seconds: float) -> http_client.HttpResponse:
    """GetDataSetList, for the health check.

    BEA's smallest metadata method: it needs the UserID and returns no
    statistics.
    """
    params = {"UserID": api_key, "method": "GetDataSetList", "ResultFormat": "JSON"}
    return probe_url(f"{API_URL}?{urlencode(params)}", timeout_seconds=timeout_seconds)


def clear_bea_cache() -> None:
    """Drop every cached BEA table. For tests and for an explicit refresh."""
    _CACHE.clear()


def bea_api_key(explicit: str = "") -> str:
    """The configured BEA key, argument first, environment second.

    A function rather than a module constant so setting the environment
    variable after import still takes effect.
    """
    key = str(explicit or "").strip()
    if key:
        return key
    return os.getenv(API_KEY_ENV_VAR, "").strip()


def fetch_bea_series(
    series_id: str,
    *,
    frequency: str = "Q",
    year: str = "ALL",
    limit: int | None = None,
    timeout_seconds: float = DEFAULT_TIMEOUT_SECONDS,
    api_key: str = "",
    cache_ttl_seconds: float = DEFAULT_CACHE_TTL_SECONDS,
) -> EconomicSeries:
    """One BEA table line as a series, observations ascending by date.

    ``limit=n`` returns the LAST n observations, still ascending.

    Raises ``BeaSeriesError`` with an actionable message when no key is
    configured, when BEA reports an error, or when the table line yields no
    numeric observations. It never returns an empty series -- see the module
    docstring.
    """
    dataset, table, line = _resolve(series_id)
    requested_frequency = str(frequency or "").strip().upper()
    if requested_frequency not in _FREQUENCY_MAP:
        raise ValueError(
            f"BEA frequency {frequency!r} is not one of {sorted(_FREQUENCY_MAP)}"
        )
    bound = _limit(limit)

    key = bea_api_key(api_key)
    if not key:
        raise BeaSeriesError(
            "BEA requires a registration key and none is configured, so "
            f"{dataset}/{table}/{line} cannot be fetched. Set {API_KEY_ENV_VAR} "
            "(free, from https://apps.bea.gov/api/signup/) or pass api_key=. "
            "BEA has no keyless path; FRED serves much of the same NIPA data "
            "without one."
        )

    observations, metadata = _observations(
        dataset,
        table,
        line,
        frequency=requested_frequency,
        year=str(year or "ALL").strip() or "ALL",
        api_key=key,
        timeout_seconds=timeout_seconds,
        cache_ttl_seconds=cache_ttl_seconds,
    )
    if bound is not None:
        observations = observations[-bound:]

    return EconomicSeries(
        source="BEA",
        series_id=f"{dataset}/{table}/{line}",
        title=metadata.get("title", ""),
        units=metadata.get("units", ""),
        seasonal_adjustment="",
        frequency=_FREQUENCY_MAP.get(requested_frequency, ""),
        observations=observations,
        source_url=TABLE_PAGE_URL,
        retrieved_at=_now_iso(),
        revision_basis=REVISED_LATEST,
    )


# --------------------------------------------------------------------------
# transport
# --------------------------------------------------------------------------

def _observations(
    dataset: str,
    table: str,
    line: str,
    *,
    frequency: str,
    year: str,
    api_key: str,
    timeout_seconds: float,
    cache_ttl_seconds: float,
) -> tuple[tuple[Observation, ...], dict[str, str]]:
    """One request, cached WITHOUT the key in the cache key.

    The key is a credential, not part of the series identity: including it
    would mean rotating a key silently re-fetches everything, and it would put
    the credential in a dict that a traceback can print.
    """
    ttl = float(cache_ttl_seconds or 0)
    key = (dataset, table, line, f"{frequency}:{year}")
    cached = _CACHE.get(key, ttl_seconds=ttl)
    if cached is not None:
        return cached

    params = {
        "UserID": api_key,
        "method": "GetData",
        "datasetname": dataset,
        "TableName": table,
        "LineNumber": line,
        "Frequency": frequency,
        "Year": year,
        "ResultFormat": "JSON",
    }
    text = read_url(
        f"{API_URL}?{urlencode(params)}",
        accept="application/json",
        timeout_seconds=timeout_seconds,
    )
    payload = json_payload(text, source="BEA", error=BeaSeriesError)
    rows, notes = _results(payload, dataset=dataset, table=table, line=line)

    observations = ascending(_parse_rows(rows, line=line))
    if not observations:
        raise BeaSeriesError(
            f"No numeric BEA observations returned for {dataset}/{table} line {line} "
            f"at frequency {frequency}."
        )

    result = (observations, _metadata(rows, notes))
    _CACHE.put(key, result, ttl_seconds=ttl)
    return result


def _results(
    payload: Any, *, dataset: str, table: str, line: str
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """``Results.Data`` and ``Results.Notes``, or BEA's own error.

    BEA reports failures at ``BEAAPI.Error`` and at ``BEAAPI.Results.Error``
    depending on which layer rejected the call, and ``Results`` is sometimes a
    LIST of result objects when a request spans tables. All three shapes are
    handled here rather than at the call site.
    """
    if not isinstance(payload, dict):
        raise BeaSeriesError(f"BEA returned {type(payload).__name__}, not an object.")
    envelope = payload.get("BEAAPI")
    envelope = envelope if isinstance(envelope, dict) else payload

    error = envelope.get("Error")
    if error:
        raise BeaSeriesError(f"BEA rejected {dataset}/{table}: {_describe_error(error)}")

    results = envelope.get("Results")
    if isinstance(results, list):
        results = results[0] if results and isinstance(results[0], dict) else {}
    if not isinstance(results, dict):
        raise BeaSeriesError(
            f"BEA returned no Results object for {dataset}/{table} line {line}."
        )
    if results.get("Error"):
        raise BeaSeriesError(
            f"BEA rejected {dataset}/{table}: {_describe_error(results['Error'])}"
        )

    data = results.get("Data")
    data = data if isinstance(data, list) else []
    notes = results.get("Notes")
    notes = notes if isinstance(notes, list) else []
    return (
        [row for row in data if isinstance(row, dict)],
        [note for note in notes if isinstance(note, dict)],
    )


def _describe_error(error: Any) -> str:
    if isinstance(error, list):
        error = error[0] if error else {}
    if isinstance(error, dict):
        described = _clean(
            error.get("APIErrorDescription")
            or error.get("ErrorDetail")
            or error.get("@APIErrorDescription")
        )
        return described or "no reason given"
    return _clean(error) or "no reason given"


# --------------------------------------------------------------------------
# parsing
# --------------------------------------------------------------------------

def _parse_rows(rows: list[dict[str, Any]], *, line: str) -> list[Observation]:
    """BEA data rows to observations, keeping only the requested line.

    BEA honours ``LineNumber`` server-side, but a table whose rows carry
    ``LineNumber`` is filtered again here: a response that quietly widened to
    the whole table would otherwise arrive as several values per period and be
    collapsed by date into whichever row came last.
    """
    parsed: list[Observation] = []
    for row in rows:
        row_line = _clean(row.get("LineNumber"))
        if row_line and row_line != line:
            continue
        date_text = _period_to_date(row.get("TimePeriod"))
        value = _float_or_none(row.get("DataValue"))
        if not date_text or value is None:
            continue
        parsed.append(Observation(date=date_text, value=value))
    return parsed


def _period_to_date(period: Any) -> str:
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


def _metadata(rows: list[dict[str, Any]], notes: list[dict[str, Any]]) -> dict[str, str]:
    """Title from the line description, units from ``CL_UNIT``.

    ``UNIT_MULT`` is reported alongside rather than applied to the values: BEA
    publishes the figures already scaled as its own tables display them, and
    multiplying them here would make this fetcher's numbers disagree with the
    table the user is reading.
    """
    title = ""
    units = ""
    for row in rows:
        title = title or _clean(row.get("LineDescription"))
        unit = _clean(row.get("CL_UNIT"))
        multiplier = _clean(row.get("UNIT_MULT"))
        if unit and not units:
            units = f"{unit} (x10^{multiplier})" if multiplier and multiplier != "0" else unit
    if not title:
        for note in notes:
            title = _clean(note.get("NoteText"))
            if title:
                break
    return {"title": title, "units": units}


# --------------------------------------------------------------------------
# helpers
# --------------------------------------------------------------------------

def _resolve(series_id: str) -> tuple[str, str, str]:
    """``("NIPA", "T10101", "1")`` from ``"NIPA/T10101/1"``.

    Each part is validated rather than interpolated as given: all three land in
    a query string sent to a federal API.
    """
    text = str(series_id or "").strip().strip("/")
    if not text:
        raise ValueError("Missing BEA series id.")
    parts = [part.strip() for part in text.split("/")]
    if len(parts) != 3 or not all(parts):
        raise ValueError(
            f"BEA id {series_id!r} must be 'DATASET/TABLE/LINE', e.g. 'NIPA/T10101/1'"
        )
    for part in parts:
        if not _IDENTIFIER.match(part):
            raise ValueError(f"BEA id part {part!r} is not a plain identifier.")
    dataset, table, line = parts
    return dataset.upper(), table.upper(), line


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
    if value is None:
        return None
    text = str(value).strip().replace(",", "")
    if not text or text in {"(NA)", "(D)", "...", "-", "."}:
        return None
    try:
        return float(text)
    except ValueError:
        return None


def _now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()
