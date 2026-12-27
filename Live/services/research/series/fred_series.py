"""The one FRED observation fetch path in ReEquity (bd ReEquity-liz.11).

It replaces three:

* ``evidence_hydration._fetch_fred_csv_observations`` -- fredgraph.csv, full
  history, ascending, raised on no numeric rows.
* ``research_analyst_gap_fill._fetch_fred_observations`` -- the JSON API with
  ``sort_order=desc``, last 6, returned ``[]`` with no API key.
* ``research_autolab.download_fred_macro.download_fred_graph_csv`` --
  fredgraph.csv again, different timeout, different column fallback.

All three now delegate here. Keeping any of them would leave two
implementations of one concept, which AGENTS.md rule 6 calls a bug. So do
``research_analyst_macro_anchors`` and, since bd ReEquity-ul2,
``fred_connector.fetch_series_observations`` (the JSON API with
``sort_order=desc`` and an ``observation_start`` window, which is why this
module now takes an observation window).

Transport: fredgraph.csv first, always
--------------------------------------
``https://fred.stlouisfed.org/graph/fredgraph.csv`` needs no API key, so the
observations work on a stock install with nothing configured. The JSON API at
``api.stlouisfed.org`` is used ONLY to enrich metadata (title, units, seasonal
adjustment, frequency) and only when a key is present. A missing or rejected
key degrades to empty metadata strings -- never to an exception and never to
zero observations. Getting the numbers must not depend on a credential.

The request is made by ``transport.read_url``, the package's one HTTP seam,
which builds the identity headers at call time and sends them through the
shared client in ``services.net.http_client``.

Observation window
------------------
``observation_start`` / ``observation_end`` bound the observations by date,
inclusive on both ends, either side optional. They are sent to FRED as
fredgraph.csv's ``cosd`` / ``coed`` and ALSO enforced on the parsed rows, so
the result does not depend on the server honouring them. The window is applied
before ``limit``: ``limit=n`` is the last n numeric observations inside it.
With no window the request URL is exactly what it was before the window
existed (bd ReEquity-ul2, which folded ``fred_connector``'s own windowed fetch
into this module).

Caching
-------
Keyed, 24h, in-process, keyed on ``(series_id, limit, observation_start,
observation_end)``. The implementation now
lives in ``transport.SeriesCache``, shared with the slice B fetchers, rather
than being a private dict here -- five copies of one cache is the mechanism
AGENTS.md rule 6 names. Pass ``cache_ttl_seconds=0`` to bypass it;
``clear_series_cache()`` resets it. Tests use both and never reach the network:
they replace ``_read_url``, a delegate to ``transport.read_url``, or the shared
client's session.
"""

from __future__ import annotations

import csv
import io
import json
from datetime import date, datetime, timedelta, timezone
from typing import Any
from urllib.parse import quote, urlencode

from services.net import http_client

from .models import REVISED_LATEST, EconomicSeries, Observation
from .ordering import ascending
from .transport import (
    CACHE_MAX_ENTRIES,
    SeriesCache,
    SeriesFetchError,
    probe_url,
    read_url,
)

GRAPH_CSV_URL = "https://fred.stlouisfed.org/graph/fredgraph.csv"
SERIES_METADATA_URL = "https://api.stlouisfed.org/fred/series"
SERIES_PAGE_URL = "https://fred.stlouisfed.org/series/{series_id}"
#: The root category: the smallest documented call that requires the api_key,
#: and it names no series. Used only to check the key.
KEY_CHECK_URL = "https://api.stlouisfed.org/fred/category"
#: A monthly series, so the health probe's short window is a few rows.
PROBE_SERIES_ID = "FEDFUNDS"

DEFAULT_TIMEOUT_SECONDS = 12.0
DEFAULT_CACHE_TTL_SECONDS = 24 * 60 * 60

#: FRED's ``frequency_short`` spellings mapped onto this layer's five. Anything
#: else (bi-weekly, semiannual) becomes "" rather than being rounded to a
#: neighbour, because ``transforms.yoy`` picks its lag from this value.
_FREQUENCY_MAP = {"D": "D", "W": "W", "BW": "", "M": "M", "Q": "Q", "SA": "", "A": "A"}

_CacheKey = tuple[str, int | None, str, str]
_CACHE: SeriesCache[_CacheKey, tuple[Observation, ...]] = SeriesCache(CACHE_MAX_ENTRIES)


class FredSeriesError(SeriesFetchError):
    """FRED returned nothing usable for a series.

    Still a ``RuntimeError``, which two of the three replaced fetchers raised;
    ``SeriesFetchError`` subclasses it so that stays true.
    """


def probe_fred_key(api_key: str, *, timeout_seconds: float) -> http_client.HttpResponse:
    """Ask the JSON API whether it accepts ``api_key``. For the health check."""
    params = {"api_key": api_key, "file_type": "json"}
    return probe_url(f"{KEY_CHECK_URL}?{urlencode(params)}", timeout_seconds=timeout_seconds)


def probe_fred_data(*, timeout_seconds: float) -> http_client.HttpResponse:
    """Ask the keyless download host, where observations come from, for a few rows."""
    start = date.today() - timedelta(days=120)
    params = {"id": PROBE_SERIES_ID, "cosd": start.isoformat()}
    return probe_url(f"{GRAPH_CSV_URL}?{urlencode(params)}", timeout_seconds=timeout_seconds)


def clear_series_cache() -> None:
    """Drop every cached series. For tests and for an explicit refresh."""
    _CACHE.clear()


def fetch_fred_series(
    series_id: str,
    *,
    limit: int | None = None,
    timeout_seconds: float = DEFAULT_TIMEOUT_SECONDS,
    api_key: str = "",
    cache_ttl_seconds: float = DEFAULT_CACHE_TTL_SECONDS,
    observation_start: str | None = None,
    observation_end: str | None = None,
) -> EconomicSeries:
    """One FRED series, observations ALWAYS ascending by date.

    ``limit=None`` returns the full published history. ``limit=n`` returns the
    LAST n observations -- still ascending. The descending order one call site
    used to get from ``sort_order=desc`` was an implementation detail of its
    transport, not a contract, and it is gone.

    ``observation_start`` / ``observation_end`` are ISO dates bounding the
    observations, inclusive; see the module docstring. A malformed or inverted
    window raises ``ValueError`` before any request.

    Raises ``FredSeriesError`` when FRED returns no numeric observations, which
    is what all three replaced fetchers did (two as ``RuntimeError``, which this
    subclasses).
    """
    normalized = str(series_id or "").upper().strip()
    if not normalized:
        raise ValueError("Missing FRED series id.")
    bound = _limit(limit)
    start, end = _window(observation_start, observation_end)

    observations = _observations(
        normalized,
        limit=bound,
        start=start,
        end=end,
        timeout_seconds=timeout_seconds,
        cache_ttl_seconds=cache_ttl_seconds,
    )
    metadata = _metadata(normalized, api_key=api_key, timeout_seconds=timeout_seconds)

    return EconomicSeries(
        source="FRED",
        series_id=normalized,
        title=metadata.get("title", ""),
        units=metadata.get("units", ""),
        seasonal_adjustment=metadata.get("seasonal_adjustment", ""),
        frequency=metadata.get("frequency", ""),
        observations=observations,
        source_url=SERIES_PAGE_URL.format(series_id=normalized),
        retrieved_at=_now_iso(),
        revision_basis=REVISED_LATEST,
    )


def fetch_fred_observation_rows(
    series_id: str,
    *,
    limit: int | None = None,
    timeout_seconds: float = DEFAULT_TIMEOUT_SECONDS,
    cache_ttl_seconds: float = DEFAULT_CACHE_TTL_SECONDS,
    observation_start: str | None = None,
    observation_end: str | None = None,
) -> list[dict[str, Any]]:
    """Ascending ``{"date", "value"}`` rows, for call sites that want no model.

    A thin projection of ``fetch_fred_series`` so a caller that only writes a
    two-column CSV does not pay for a metadata lookup. It is NOT a second fetch
    path: the HTTP, parsing and caching are the same code.
    """
    normalized = str(series_id or "").upper().strip()
    if not normalized:
        raise ValueError("Missing FRED series id.")
    bound = _limit(limit)
    start, end = _window(observation_start, observation_end)
    observations = _observations(
        normalized,
        limit=bound,
        start=start,
        end=end,
        timeout_seconds=timeout_seconds,
        cache_ttl_seconds=cache_ttl_seconds,
    )
    return [{"date": item.date, "value": item.value} for item in observations]


# --------------------------------------------------------------------------
# transport
# --------------------------------------------------------------------------

def _read_url(url: str, *, accept: str, timeout_seconds: float) -> str:
    """FRED's name for the package transport; tests replace it here."""
    return read_url(url, accept=accept, timeout_seconds=timeout_seconds)


def _observations(
    series_id: str,
    *,
    limit: int | None,
    start: str,
    end: str,
    timeout_seconds: float,
    cache_ttl_seconds: float,
) -> tuple[Observation, ...]:
    key = (series_id, limit, start, end)
    ttl = float(cache_ttl_seconds or 0)
    cached = _CACHE.get(key, ttl_seconds=ttl)
    if cached is not None:
        return cached

    url = f"{GRAPH_CSV_URL}?id={quote(series_id, safe='')}"
    if start:
        url += f"&cosd={start}"
    if end:
        url += f"&coed={end}"
    payload = _read_url(url, accept="text/csv,*/*", timeout_seconds=timeout_seconds)
    rows = [
        row
        for row in _parse_graph_csv(payload, series_id)
        if (not start or row.date >= start) and (not end or row.date <= end)
    ]

    if not rows:
        raise FredSeriesError(f"No numeric FRED observations returned for {series_id}.")

    if limit is not None:
        rows = rows[-limit:]
    observations = tuple(rows)

    _CACHE.put(key, observations, ttl_seconds=ttl)
    return observations


def _parse_graph_csv(payload: str, series_id: str) -> list[Observation]:
    """fredgraph.csv to ascending observations.

    Ordering and duplicate collapsing are ``ordering.ascending``, shared with
    the slice B fetchers rather than inlined here.

    The three replaced fetchers each had their own column-name fallback; this
    is the union of them. The value column is normally named for the series,
    but FRED has shipped ``VALUE`` too, and the date column has appeared as
    ``observation_date`` and ``DATE``.
    """
    rows: list[Observation] = []
    reader = csv.DictReader(io.StringIO(payload))
    for row in reader:
        if not isinstance(row, dict):
            continue
        date_text = _clean(
            row.get("observation_date") or row.get("DATE") or row.get("date")
        )
        raw_value = row.get(series_id)
        if raw_value is None:
            raw_value = row.get("VALUE")
        if raw_value is None:
            for column, value in row.items():
                if column and column.strip().lower() not in {"observation_date", "date"}:
                    raw_value = value
                    break
        value = _float_or_none(raw_value)
        if not date_text or value is None or not _is_iso_date(date_text):
            continue
        rows.append(Observation(date=date_text, value=value))

    return list(ascending(rows))


def _metadata(series_id: str, *, api_key: str, timeout_seconds: float) -> dict[str, str]:
    """Title/units/seasonal adjustment/frequency, or empty strings.

    Never raises. Metadata is a nicety; the observations are the data, and a
    stock install has no FRED key at all.
    """
    key = str(api_key or "").strip()
    if not key:
        return {}
    params = {"series_id": series_id, "api_key": key, "file_type": "json"}
    try:
        payload = _read_url(
            f"{SERIES_METADATA_URL}?{urlencode(params)}",
            accept="application/json",
            timeout_seconds=timeout_seconds,
        )
        entries = json.loads(payload).get("seriess") or []
        entry = entries[0] if entries and isinstance(entries[0], dict) else {}
    except Exception:
        return {}
    frequency_short = _clean(entry.get("frequency_short")).upper()
    return {
        "title": _clean(entry.get("title")),
        "units": _clean(entry.get("units")),
        "seasonal_adjustment": _clean(entry.get("seasonal_adjustment")),
        "frequency": _FREQUENCY_MAP.get(frequency_short, ""),
    }


# --------------------------------------------------------------------------
# helpers
# --------------------------------------------------------------------------

def _limit(limit: int | None) -> int | None:
    if limit is None:
        return None
    bound = int(limit)
    if bound < 1:
        raise ValueError(f"limit must be at least 1 or None for full history, got {limit!r}")
    return bound


def _window(observation_start: str | None, observation_end: str | None) -> tuple[str, str]:
    """The window as two ISO dates, ``""`` for an open side. Validated."""
    start = str(observation_start or "").strip()
    end = str(observation_end or "").strip()
    for name, text in (("observation_start", start), ("observation_end", end)):
        if text and not _is_iso_date(text):
            raise ValueError(f"{name} must be an ISO date (YYYY-MM-DD), got {text!r}")
    if start and end and start > end:
        raise ValueError(f"observation_start {start!r} is after observation_end {end!r}")
    return start, end


def _clean(value: Any) -> str:
    return " ".join(str(value or "").strip().split())


def _float_or_none(value: Any) -> float | None:
    text = str(value or "").strip()
    if not text or text == ".":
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
