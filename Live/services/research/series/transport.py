"""The one HTTP seam and the one cache for economic-series fetchers.

bd ReEquity-liz.11 slice B. Slice A shipped ``fred_series`` with its own
``_read_url`` and its own module-level cache dict. Slice B adds four more
sources, and four more private copies of "read a URL with identity headers,
remember the answer for a day" would be exactly the mechanism AGENTS.md rule 6
names: two implementations of one concept is a bug, not a migration. So the
read and the cache live here once and every fetcher in this package uses them.

Why ``fred_series._read_url`` still exists
------------------------------------------
It is not a sixth copy by accident. That name is the monkeypatch point bound by
roughly a dozen slice A tests, and
``tests/test_one_fred_fetch_path.py::test_the_series_layer_itself_still_sends_identity_headers``
asserts on the exact source line that constructs its ``Request``. Folding it
into this module would mean rewriting those tests to match new code, which is
the one thing AGENTS.md rule 5 forbids. Its CACHE, which no test reaches into,
has been folded in here -- so there is one cache implementation, and the
remaining duplication is four lines of transport pinned in place by a guard
test. ``test_series_transport_has_one_home.py`` bounds it: those are the only
two places in this package allowed to construct a request.

Identity headers are built INSIDE each call, never at import. ``http_identity``
records a call site that froze its header dict at import time, so setting the
environment variable afterwards had no effect. Every request is a
``urllib.request.Request`` object: ``urlopen`` on a bare URL string cannot
carry a header at all and silently sends the urllib default.
"""

from __future__ import annotations

import json
import time
from typing import Any, Generic, Hashable, TypeVar
from urllib.request import Request, urlopen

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

    ``data`` makes it a POST, which BLS's v2 timeseries endpoint needs; every
    other source here is a GET and leaves it ``None``.
    """
    extra: dict[str, str] = {}
    if content_type:
        extra["Content-Type"] = content_type
    request = Request(url, data=data, headers=research_headers(accept=accept, **extra))
    with urlopen(request, timeout=timeout_seconds) as response:  # noqa: S310 - fixed official endpoints
        return response.read().decode("utf-8", errors="replace")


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

    def get(self, key: KeyType, *, ttl_seconds: float) -> ValueType | None:
        ttl = float(ttl_seconds or 0)
        if ttl <= 0:
            return None
        entry = self._entries.get(key)
        if entry is None:
            return None
        if time.monotonic() - entry[0] >= ttl:
            return None
        return entry[1]

    def put(self, key: KeyType, value: ValueType, *, ttl_seconds: float) -> None:
        if float(ttl_seconds or 0) <= 0:
            return
        self._entries.pop(key, None)
        self._entries[key] = (time.monotonic(), value)
        while len(self._entries) > self._max_entries:
            self._entries.pop(next(iter(self._entries)))

    def clear(self) -> None:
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
