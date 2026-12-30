"""SEC EDGAR SIC-code peers, cached on disk (bd ReEquity-2oy.4).

Data
----
* ``https://www.sec.gov/files/company_tickers.json`` -- every ticker with an
  SEC filer behind it, ticker -> CIK. Parsed by
  :func:`services.research.sec_newsroom_adapter.parse_company_tickers`, the
  repo's one parser for that file.
* ``https://data.sec.gov/submissions/CIK##########.json`` -- one filer's
  ``sic`` and ``sicDescription``.

Requests go through the shared HTTP client with the shared SEC headers
(:func:`~services.research.http_identity.sec_headers`, which carry the contact
email SEC requires); this module is a consumer of that client, not a second
one. With no contact configured nothing is sent at all: the lookup fails as
:class:`SecUnavailable` carrying the instruction to set one (bd ReEquity-6ib).

Peers and their ranking
-----------------------
A peer is another filer whose SIC code equals the seed's. Peers are ranked by
their position in SEC's ``company_tickers.json``. SEC publishes that file in a
fixed order which in practice tracks company size (the largest filers come
first); SEC does not document the order, so treat it as a size *proxy*, not a
market-cap ranking. Several tickers sharing one CIK (share classes) count once,
under the first ticker listed.

There is no SEC endpoint that lists filers by SIC code in JSON, so peers are
found by walking the ticker file in rank order and looking up each filer's SIC.
Every lookup is cached, and at most ``lookup_budget`` uncached lookups happen
per call. The first call for an industry therefore sees peers among the
largest filers; coverage grows as the cache fills. That bound is deliberate:
the caller is a Dash click handler.

Cache, freshness and SEC's rate limit
-------------------------------------
One JSON file, resolved by the caller at runtime (``default_cache_path``),
holds the ticker list and each looked-up filer, each with ``fetched_at``.
Ticker list: fresh for 7 days. Filer SIC: 30 days (SIC codes rarely change).
:meth:`SecSicPeerIndex.refresh` marks everything stale. A stale entry is still
used when SEC cannot be reached. Requests are spaced at least 0.1 s apart
process-wide, SEC's published fair-access ceiling of 10 requests per second.
"""

from __future__ import annotations

import json
import os
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable

SEC_TICKERS_URL = "https://www.sec.gov/files/company_tickers.json"
SEC_SUBMISSIONS_URL = "https://data.sec.gov/submissions/CIK{cik:010d}.json"

TICKERS_TTL_SECONDS = 7 * 86400
COMPANY_TTL_SECONDS = 30 * 86400
#: SEC fair access: no more than 10 requests per second.
MIN_REQUEST_INTERVAL_SECONDS = 0.1
DEFAULT_LOOKUP_BUDGET = 40
REQUEST_TIMEOUT_SECONDS = 10.0
CACHE_SCHEMA = 1

FetchJson = Callable[[str], Any]


class SecUnavailable(RuntimeError):
    """SEC could not be reached and nothing usable was cached."""


def default_cache_path(live_root: Path) -> Path:
    return Path(live_root) / "data" / "sec_industry" / "sec_sic_cache.json"


def default_fetch_json(url: str) -> Any:
    from services.net import http_client
    from services.research.http_identity import sec_headers

    return http_client.get(url, headers=sec_headers(), timeout=REQUEST_TIMEOUT_SECONDS).json()


def fetch_failure_text(exc: BaseException) -> str:
    """How a failed SEC fetch is described to the user.

    A missing contact email is a setup instruction, not a network fault, so it
    is passed through verbatim (bd ReEquity-6ib); anything else keeps its
    exception class, which is what distinguishes a timeout from a 403 in the
    Symbol Explorer note.
    """
    from services.research.http_identity import SecContactMissing

    if isinstance(exc, SecContactMissing):
        return str(exc)
    return f"{type(exc).__name__}: {exc}"


class RateLimiter:
    """Spaces calls at least ``interval`` seconds apart, across threads."""

    def __init__(
        self,
        interval: float,
        *,
        clock: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        self.interval = interval
        self._clock = clock
        self._sleep = sleep
        self._next_allowed = 0.0
        self._lock = threading.Lock()

    def wait(self) -> None:
        with self._lock:
            now = self._clock()
            delay = self._next_allowed - now
            if delay > 0:
                self._sleep(delay)
                now += delay
            self._next_allowed = now + self.interval


#: One limiter for every index in the process: SEC counts per client, not per
#: object.
SEC_RATE_LIMITER = RateLimiter(MIN_REQUEST_INTERVAL_SECONDS)


@dataclass(frozen=True)
class SecPeer:
    symbol: str
    name: str
    cik: int
    sic: str
    sic_description: str
    #: 1-based position in SEC's company_tickers.json (a size proxy).
    size_rank: int


def _empty_state() -> dict[str, Any]:
    return {
        "schema": CACHE_SCHEMA,
        "tickers": {"fetched_at": 0.0, "rows": []},
        "companies": {},
    }


class SecSicPeerIndex:
    def __init__(
        self,
        cache_path: Path,
        *,
        fetch_json: FetchJson | None = None,
        rate_limiter: RateLimiter | None = None,
        clock: Callable[[], float] = time.time,
        lookup_budget: int = DEFAULT_LOOKUP_BUDGET,
    ) -> None:
        self.cache_path = Path(cache_path)
        self._fetch_json = fetch_json or default_fetch_json
        self._rate_limiter = rate_limiter or SEC_RATE_LIMITER
        self._clock = clock
        self.lookup_budget = max(0, int(lookup_budget))
        self.last_error = ""
        self._state: dict[str, Any] | None = None
        self._dirty = False
        self._lock = threading.RLock()

    # -- cache file ---------------------------------------------------------
    def _loaded(self) -> dict[str, Any]:
        if self._state is None:
            state = _empty_state()
            try:
                raw = json.loads(self.cache_path.read_text(encoding="utf-8"))
                if isinstance(raw, dict) and raw.get("schema") == CACHE_SCHEMA:
                    state.update(raw)
            except (OSError, ValueError):
                pass
            self._state = state
        return self._state

    def _save(self) -> None:
        if not self._dirty or self._state is None:
            return
        self.cache_path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.cache_path.with_name(self.cache_path.name + ".tmp")
        tmp.write_text(json.dumps(self._state), encoding="utf-8")
        os.replace(tmp, self.cache_path)
        self._dirty = False

    def refresh(self) -> None:
        """Mark every cached entry stale; the next use refetches from SEC."""
        with self._lock:
            state = self._loaded()
            state["tickers"]["fetched_at"] = 0.0
            for entry in state["companies"].values():
                entry["fetched_at"] = 0.0
            self._dirty = True
            self._save()

    def _fetch(self, url: str) -> Any:
        self._rate_limiter.wait()
        return self._fetch_json(url)

    def _is_fresh(self, fetched_at: Any, ttl: float) -> bool:
        try:
            return self._clock() - float(fetched_at) < ttl
        except (TypeError, ValueError):
            return False

    # -- the two endpoints --------------------------------------------------
    def ticker_rows(self) -> list[dict[str, Any]]:
        """company_tickers.json as ``[{ticker, cik, title}]`` in SEC's order."""
        from services.research.sec_newsroom_adapter import parse_company_tickers

        state = self._loaded()
        cached = state["tickers"]
        if cached.get("rows") and self._is_fresh(cached.get("fetched_at"), TICKERS_TTL_SECONDS):
            return cached["rows"]
        try:
            mapped = parse_company_tickers(self._fetch(SEC_TICKERS_URL))
        except Exception as exc:
            self.last_error = fetch_failure_text(exc)
            if cached.get("rows"):
                return cached["rows"]
            raise SecUnavailable(self.last_error) from None
        if not mapped:
            # An empty answer is not a reason to discard a good cache.
            if cached.get("rows"):
                return cached["rows"]
            raise SecUnavailable("SEC company_tickers.json was empty")
        rows = [
            {"ticker": row["ticker"], "cik": row["cik"], "title": row["title"]}
            for row in mapped.values()
        ]
        state["tickers"] = {"fetched_at": self._clock(), "rows": rows}
        self._dirty = True
        return rows

    def _cached_company(self, cik: int) -> dict[str, Any] | None:
        return self._loaded()["companies"].get(str(cik))

    def _fresh_company(self, cik: int) -> dict[str, Any] | None:
        entry = self._cached_company(cik)
        if entry and self._is_fresh(entry.get("fetched_at"), COMPANY_TTL_SECONDS):
            return entry
        return None

    def company(self, cik: int) -> dict[str, Any]:
        """``{name, sic, sic_description}`` for one CIK, from cache or SEC."""
        fresh = self._fresh_company(cik)
        if fresh is not None:
            return fresh
        try:
            raw = self._fetch(SEC_SUBMISSIONS_URL.format(cik=int(cik)))
        except Exception as exc:
            self.last_error = fetch_failure_text(exc)
            stale = self._cached_company(cik)
            if stale is not None:
                return stale
            raise SecUnavailable(self.last_error) from None
        raw = raw if isinstance(raw, dict) else {}
        entry = {
            "name": str(raw.get("name") or ""),
            "sic": str(raw.get("sic") or "").strip(),
            "sic_description": str(raw.get("sicDescription") or "").strip(),
            "fetched_at": self._clock(),
        }
        self._loaded()["companies"][str(int(cik))] = entry
        self._dirty = True
        return entry

    # -- public queries -----------------------------------------------------
    def industry(self, symbol: str) -> dict[str, Any] | None:
        """The SEC industry of ``symbol``, or None when SEC has no such filer.

        Raises :class:`SecUnavailable` when SEC cannot be reached and nothing
        is cached.
        """
        symbol = str(symbol or "").strip().upper()
        with self._lock:
            try:
                for row in self.ticker_rows():
                    if row["ticker"] == symbol:
                        entry = self.company(row["cik"])
                        return {
                            "symbol": symbol,
                            "cik": row["cik"],
                            "name": entry.get("name") or row["title"],
                            "sic": entry.get("sic", ""),
                            "sic_description": entry.get("sic_description", ""),
                        }
                return None
            finally:
                self._save()

    def peers(self, symbol: str, limit: int = 10) -> list[SecPeer]:
        """Filers with ``symbol``'s SIC code, best size rank first."""
        limit = max(0, int(limit))
        with self._lock:
            try:
                return self._peers(str(symbol or "").strip().upper(), limit)
            finally:
                self._save()

    def _peers(self, symbol: str, limit: int) -> list[SecPeer]:
        rows = self.ticker_rows()
        seed = next((row for row in rows if row["ticker"] == symbol), None)
        if seed is None or limit == 0:
            return []
        sic = self.company(seed["cik"]).get("sic", "")
        if not sic:
            return []

        budget = self.lookup_budget
        peers: list[SecPeer] = []
        seen_ciks = {seed["cik"]}
        for rank, row in enumerate(rows, start=1):
            if len(peers) >= limit:
                break
            cik = row["cik"]
            if cik in seen_ciks:
                continue
            seen_ciks.add(cik)
            entry = self._fresh_company(cik)
            if entry is None and budget > 0:
                budget -= 1
                try:
                    entry = self.company(cik)
                except SecUnavailable:
                    budget = 0  # SEC went away mid-walk: finish from cache.
                    entry = None
            if entry is None:
                entry = self._cached_company(cik)
            if entry and entry.get("sic") == sic:
                peers.append(
                    SecPeer(
                        symbol=row["ticker"],
                        name=entry.get("name") or row["title"],
                        cik=cik,
                        sic=sic,
                        sic_description=entry.get("sic_description", ""),
                        size_rank=rank,
                    )
                )
        return peers
