"""The one HTTP seam and the one cache for economic-series fetchers.

bd ReEquity-liz.11 slice B. Slice A shipped ``fred_series`` with its own
``_read_url`` and its own module-level cache dict. Slice B adds four more
sources, and four more private copies of "read a URL with identity headers,
remember the answer for a day" would be exactly the mechanism AGENTS.md rule 6
names: two implementations of one concept is a bug, not a migration. So the
read and the cache live here once and every fetcher in this package uses them.

The request itself is made by ``services.net.http_client``, the app's one
outbound client, so timeouts, retries and failure types are the same here as
everywhere else. ``fred_series._read_url`` is a one-line delegate to
``read_url``, kept because tests replace it by name. The client's ETag
revalidation is not a substitute for ``SeriesCache``: only the latter avoids
contacting the server.

Identity headers are built INSIDE each call, never at import. ``http_identity``
records a call site that froze its header dict at import time, so setting the
environment variable afterwards had no effect.
"""

from __future__ import annotations

import json
import threading
import time
from typing import Any, Generic, Hashable, TypeVar

from services.net import http_client
from services.research.http_identity import research_headers

DEFAULT_TIMEOUT_SECONDS = 12.0
DEFAULT_CACHE_TTL_SECONDS = 24 * 60 * 60
CACHE_MAX_ENTRIES = 128


class SeriesFetchError(RuntimeError):
    """A source returned nothing usable for a series.

    The base of every per-source error in this package, so a consumer that
    charts "whatever the catalog can give me" can catch one class. Each source
    still raises its own subclass, because a caller that knows it asked BLS
    wants to say so in its message.
    """


def read_url(
    url: str,
    *,
    accept: str,
    timeout_seconds: float = DEFAULT_TIMEOUT_SECONDS,
    data: bytes | None = None,
    content_type: str = "",
) -> str:
    """The HTTP seam for this package. Tests replace this one function.

    Failures propagate as ``http_client``'s ``NetworkError``, ``StatusError``
    or ``RetriesExhausted``, so a caller can tell them apart.

    ``data`` makes it a POST, which BLS's v2 timeseries endpoint needs; every
    other source here is a GET and leaves it ``None``.
    """
    extra: dict[str, str] = {}
    if content_type:
        extra["Content-Type"] = content_type
    response = http_client.default_client.request(
        "GET" if data is None else "POST",
        url,
        headers=research_headers(accept=accept, **extra),
        data=data,
        timeout=timeout_seconds,
    )
    return response.text


def probe_url(
    url: str,
    *,
    timeout_seconds: float,
    data: bytes | None = None,
    content_type: str = "",
) -> http_client.HttpResponse:
    """One uncached request for a source health probe.

    Same seam and identity as ``read_url``, but the response comes back whole
    (a probe reports the status) and nothing is read from or stored in a cache.
    """
    extra = {"Content-Type": content_type} if content_type else {}
    return http_client.default_client.request(
        "GET" if data is None else "POST",
        url,
        headers=research_headers(accept="application/json, text/csv", **extra),
        data=data,
        timeout=timeout_seconds,
        cache=False,
    )


KeyType = TypeVar("KeyType", bound=Hashable)
ValueType = TypeVar("ValueType")


class SeriesCache(Generic[KeyType, ValueType]):
    """A per-source, in-process, TTL cache. One class, one instance per source.

    Keyed per source by construction: each module owns its own instance, so
    ``("UNRATE", None)`` from BLS can never be served to a caller asking FRED.
    ``ttl_seconds=0`` on a lookup bypasses it entirely, which is how tests and
    an explicit refresh avoid it without a second code path.
    """

    def __init__(self, max_entries: int = CACHE_MAX_ENTRIES) -> None:
        self._entries: dict[KeyType, tuple[float, ValueType]] = {}
        self._max_entries = int(max_entries)
        # The Key Series panel fetches on a thread pool, so two puts can race
        # on the eviction below.
        self._lock = threading.Lock()

    def get(self, key: KeyType, *, ttl_seconds: float) -> ValueType | None:
        ttl = float(ttl_seconds or 0)
        if ttl <= 0:
            return None
        with self._lock:
            entry = self._entries.get(key)
        if entry is None:
            return None
        if time.monotonic() - entry[0] >= ttl:
            return None
        return entry[1]

    def put(self, key: KeyType, value: ValueType, *, ttl_seconds: float) -> None:
        if float(ttl_seconds or 0) <= 0:
            return
        with self._lock:
            self._entries.pop(key, None)
            self._entries[key] = (time.monotonic(), value)
            while len(self._entries) > self._max_entries:
                self._entries.pop(next(iter(self._entries)))

    def clear(self) -> None:
        with self._lock:
            self._entries.clear()

    def __len__(self) -> int:
        return len(self._entries)


def json_payload(text: str, *, source: str, error: type[SeriesFetchError]) -> Any:
    """Decode a JSON body or raise the source's own error.

    Every source here answers in JSON and every one of them can answer with an
    HTML error page instead. Without this, that arrives at the caller as a
    bare ``json.JSONDecodeError`` that names neither the source nor the series.
    """
    try:
        return json.loads(text)
    except ValueError as exc:
        raise error(f"{source} returned a body that is not JSON: {exc}") from exc
