"""The shared outbound HTTP client (bd ReEquity-liz.7).

One pooled ``requests.Session``; a timeout on every request; bounded backoff on
429 and 5xx for idempotent requests; ETag / Last-Modified revalidation; and the
ReEquity identity, which still lives in ``services.research.http_identity``.

Failures are distinguishable by class, all under :class:`HttpError`:

* :class:`NetworkError` -- no HTTP answer at all (DNS, refused, TLS, timeout).
* :class:`StatusError` -- the server answered with an error that is final.
* :class:`RetriesExhausted` -- 429/5xx persisted until the client gave up.

The cache is revalidation only. A cached body is returned solely when the
server has just answered 304; there is no TTL.
"""
from __future__ import annotations

import json
import random
import threading
import time
from collections import OrderedDict
from dataclasses import dataclass, field
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from http.cookiejar import DefaultCookiePolicy
from typing import Any, Callable, Mapping

import requests
from requests.structures import CaseInsensitiveDict

from services.net.redaction import redact_url_secrets

DEFAULT_TIMEOUT_SECONDS = 12.0
MAX_ATTEMPTS = 3
BACKOFF_BASE_SECONDS = 0.5
#: A server asking for a longer wait than this is not slept on: retrying sooner
#: would ignore it, and sleeping would hang a Dash callback thread.
MAX_RETRY_DELAY_SECONDS = 30.0
CACHE_MAX_ENTRIES = 128
CACHE_MAX_BYTES = 64 * 1024 * 1024
ERROR_BODY_MAX_BYTES = 8192

IDEMPOTENT_METHODS = frozenset({"GET", "HEAD", "OPTIONS"})


class HttpError(RuntimeError):
    """Base class of every failure this client raises.

    The message and ``url`` are always passed through
    :func:`~services.net.redaction.redact_url_secrets`: they reach the user.
    """

    def __init__(
        self,
        message: str,
        *,
        url: str,
        status: int | None = None,
        attempts: int = 1,
        body: bytes = b"",
    ) -> None:
        super().__init__(redact_url_secrets(message))
        self.url = redact_url_secrets(url)
        self.status = status
        self.attempts = attempts
        self.body = body


class NetworkError(HttpError):
    """The server could not be reached, or the connection failed mid-response.

    Raised WITHOUT the underlying ``requests`` exception as ``__cause__``:
    requests puts the full URL, key included, into its own text, and a chained
    cause is printed by every logged traceback. Its class name is kept in
    ``cause_name`` and its redacted text is in the message.
    """

    def __init__(self, message: str, *, cause_name: str = "", **kwargs: Any) -> None:
        super().__init__(message, **kwargs)
        self.cause_name = cause_name


class StatusError(HttpError):
    """The server answered with an error status that is not retried."""


class RetriesExhausted(HttpError):
    """429 or 5xx persisted; the client gave up."""


def _network_error(url: str, exc: requests.RequestException, *, attempt: int) -> NetworkError:
    return NetworkError(
        f"Network failure for {url}: {type(exc).__name__}: {exc}",
        url=url,
        attempts=attempt,
        cause_name=type(exc).__name__,
    )


@dataclass(frozen=True)
class HttpResponse:
    url: str
    status: int
    content: bytes
    headers: Mapping[str, str] = field(default_factory=CaseInsensitiveDict)
    #: True when the server answered 304 and ``content`` is the cached body.
    from_cache: bool = False

    @property
    def text(self) -> str:
        return self.content.decode("utf-8", errors="replace")

    def json(self) -> Any:
        return json.loads(self.content.decode("utf-8-sig"))


@dataclass(frozen=True)
class _CacheEntry:
    etag: str
    last_modified: str
    response: HttpResponse


class _RevalidationCache:
    def __init__(self, max_entries: int, max_bytes: int) -> None:
        self._entries: OrderedDict[tuple[str, str], _CacheEntry] = OrderedDict()
        self._max_entries = max_entries
        self._max_bytes = max_bytes
        self._bytes = 0
        self._lock = threading.Lock()

    def get(self, key: tuple[str, str]) -> _CacheEntry | None:
        with self._lock:
            entry = self._entries.get(key)
            if entry is not None:
                self._entries.move_to_end(key)
            return entry

    def put(self, key: tuple[str, str], entry: _CacheEntry | None) -> None:
        """Store ``entry``; ``None`` forgets the key."""
        with self._lock:
            old = self._entries.pop(key, None)
            if old is not None:
                self._bytes -= len(old.response.content)
            if entry is None or len(entry.response.content) > self._max_bytes:
                return
            self._entries[key] = entry
            self._bytes += len(entry.response.content)
            while len(self._entries) > self._max_entries or self._bytes > self._max_bytes:
                _, evicted = self._entries.popitem(last=False)
                self._bytes -= len(evicted.response.content)


def _retry_after_seconds(value: str | None) -> float | None:
    """Retry-After is either delta-seconds or an HTTP date."""
    text = str(value or "").strip()
    if not text:
        return None
    if text.isdigit():
        return float(text)
    try:
        when = parsedate_to_datetime(text)
    except (TypeError, ValueError):
        return None
    if when.tzinfo is None:
        when = when.replace(tzinfo=timezone.utc)
    return max(0.0, (when - datetime.now(timezone.utc)).total_seconds())


class HttpClient:
    """Thread-safe: per-request state is local, the cache is locked, and the
    session is never mutated after construction (cookies are refused)."""

    def __init__(
        self,
        *,
        session: requests.Session | None = None,
        sleep: Callable[[float], None] = time.sleep,
        jitter: Callable[[float, float], float] = random.uniform,
        max_attempts: int = MAX_ATTEMPTS,
    ) -> None:
        if session is None:
            session = requests.Session()
            session.cookies.set_policy(DefaultCookiePolicy(allowed_domains=[]))
        self.session = session
        self._sleep = sleep
        self._jitter = jitter
        self._max_attempts = max(1, int(max_attempts))
        self._cache = _RevalidationCache(CACHE_MAX_ENTRIES, CACHE_MAX_BYTES)

    def get(self, url: str, **kwargs: Any) -> HttpResponse:
        return self.request("GET", url, **kwargs)

    def post(self, url: str, **kwargs: Any) -> HttpResponse:
        return self.request("POST", url, **kwargs)

    def request(
        self,
        method: str,
        url: str,
        *,
        params: Mapping[str, Any] | None = None,
        headers: Mapping[str, str] | None = None,
        data: bytes | None = None,
        timeout: float | None = None,
        max_bytes: int | None = None,
        cache: bool = True,
    ) -> HttpResponse:
        """Return a 2xx response or raise an :class:`HttpError`.

        ``timeout`` of ``None`` or a non-positive number means the default, not
        "wait forever". ``max_bytes`` reads only the start of the body and
        bypasses the cache, as does ``cache=False``: nothing is read from it or
        stored in it, so the answer is the server's own.
        """
        # Imported here: services.research's package init imports modules that
        # import this one.
        from services.research.http_identity import (
            is_sec_url,
            research_user_agent,
            sec_user_agent,
        )

        method = method.upper()
        if params:
            try:
                url = requests.Request(method, url, params=params).prepare().url or url
            except requests.RequestException as exc:
                raise _network_error(url, exc, attempt=0) from None
        sent = CaseInsensitiveDict(headers or {})
        generic_agent = research_user_agent()
        if is_sec_url(url) and sent.get("User-Agent", generic_agent) == generic_agent:
            # SEC refuses the generic identity with HTTP 403 (bd ReEquity-6ib),
            # so every sec.gov request leaves here with the contact form --
            # including the ones whose caller only asked for research_headers()
            # (the SEC press feed, the source-health probe). A caller that set
            # its own, different User-Agent is left alone: that is an override.
            sent["User-Agent"] = sec_user_agent()
        else:
            sent.setdefault("User-Agent", generic_agent)
        if not timeout or timeout <= 0:
            timeout = DEFAULT_TIMEOUT_SECONDS

        cacheable = (
            cache and method == "GET" and max_bytes is None and "Authorization" not in sent
        )
        key = (url, str(sent.get("Accept", "")))
        entry = self._cache.get(key) if cacheable else None
        if entry is not None:
            if entry.etag:
                sent["If-None-Match"] = entry.etag
            if entry.last_modified:
                sent["If-Modified-Since"] = entry.last_modified

        attempt = 0
        while True:
            attempt += 1
            response = self._send(method, url, sent, data, timeout, max_bytes, attempt)
            status = response.status

            if status == 304 and entry is not None:
                return HttpResponse(
                    url=entry.response.url,
                    status=entry.response.status,
                    content=entry.response.content,
                    headers=entry.response.headers,
                    from_cache=True,
                )
            if 200 <= status < 300:
                if cacheable:
                    self._remember(key, response)
                return response

            failure = {
                "url": url,
                "status": status,
                "attempts": attempt,
                "body": response.content[:ERROR_BODY_MAX_BYTES],
            }
            transient = status == 429 or 500 <= status < 600
            if not transient or method not in IDEMPOTENT_METHODS:
                raise StatusError(f"HTTP {status} from {url}", **failure)

            delay = self._delay(attempt, response.headers.get("Retry-After"))
            if attempt >= self._max_attempts or delay is None:
                raise RetriesExhausted(
                    f"Gave up after {attempt} attempt(s): HTTP {status} from {url}",
                    **failure,
                )
            self._sleep(delay)

    def _send(
        self,
        method: str,
        url: str,
        headers: CaseInsensitiveDict,
        data: bytes | None,
        timeout: float,
        max_bytes: int | None,
        attempt: int,
    ) -> HttpResponse:
        try:
            raw = self.session.request(
                method,
                url,
                headers=dict(headers),
                data=data,
                timeout=timeout,
                stream=max_bytes is not None,
            )
            try:
                if max_bytes is None:
                    content = raw.content
                else:
                    content = next(raw.iter_content(chunk_size=max_bytes), b"")
            finally:
                raw.close()
        except requests.RequestException as exc:
            raise _network_error(url, exc, attempt=attempt) from None
        return HttpResponse(
            url=str(raw.url or url),
            status=int(raw.status_code),
            content=content or b"",
            headers=CaseInsensitiveDict(raw.headers),
        )

    def _delay(self, attempt: int, retry_after: str | None) -> float | None:
        """Seconds to wait before the next attempt; ``None`` means do not."""
        stated = _retry_after_seconds(retry_after)
        if stated is not None:
            return stated if stated <= MAX_RETRY_DELAY_SECONDS else None
        ceiling = min(MAX_RETRY_DELAY_SECONDS, BACKOFF_BASE_SECONDS * 2 ** (attempt - 1))
        return self._jitter(ceiling / 2, ceiling)

    def _remember(self, key: tuple[str, str], response: HttpResponse) -> None:
        etag = response.headers.get("ETag", "")
        last_modified = response.headers.get("Last-Modified", "")
        no_store = "no-store" in response.headers.get("Cache-Control", "").lower()
        if no_store or not (etag or last_modified):
            self._cache.put(key, None)
            return
        self._cache.put(key, _CacheEntry(etag, last_modified, response))


#: The app's client. Looked up at call time, so a test can swap it.
default_client = HttpClient()


def get(url: str, **kwargs: Any) -> HttpResponse:
    return default_client.get(url, **kwargs)


def post(url: str, **kwargs: Any) -> HttpResponse:
    return default_client.post(url, **kwargs)
