"""IBKR industry classification for a symbol, read-only (bd ReEquity-2oy.4).

IBKR's contract details carry ``industry`` / ``category`` / ``subcategory``
(for example ``Technology`` / ``Semiconductors`` / ``Electronic Compo-Semicon``).
This wraps the app's market-data client, :class:`core.RealTime.RealTimeIB`,
and asks it for exactly that. It is a market-data lookup and nothing else:
ReEquity is a research tool, not a broker (AGENTS.md, scope), and this class
has no method that places, submits or modifies anything.

When there is no client, or the client is not connected (tests,
``MARKET_DATA_PROVIDER=csv``, Gateway down), every lookup returns None without
raising, so callers carry on with SEC data alone. After one failed request the
lookup stops asking for the rest of its life, so a hung Gateway costs one
timeout per discovery run rather than one per symbol.
"""

from __future__ import annotations

from typing import Any

DETAIL_FIELDS = ("industry", "category", "subcategory", "long_name")
DEFAULT_TIMEOUT_SECONDS = 8.0


class IbkrContractDetailsLookup:
    def __init__(self, client: Any = None, *, timeout: float = DEFAULT_TIMEOUT_SECONDS) -> None:
        self._client = client
        self._timeout = timeout
        self._gave_up = False
        self.last_error = ""

    def is_connected(self) -> bool:
        ib = getattr(self._client, "ib", None)
        if ib is None:
            return False
        try:
            return bool(ib.isConnected())
        except Exception:
            return False

    def details(self, symbol: str) -> dict[str, str] | None:
        """``{industry, category, subcategory, long_name}`` or None."""
        if self._gave_up or not self.is_connected():
            return None
        try:
            raw = self._client.get_contract_details(symbol, timeout=self._timeout)
        except Exception as exc:
            self.last_error = f"{type(exc).__name__}: {exc}"
            self._gave_up = True
            return None
        if not isinstance(raw, dict):
            return None
        detail = {key: str(raw.get(key) or "").strip() for key in DETAIL_FIELDS}
        detail = {key: value for key, value in detail.items() if value}
        if not any(detail.get(key) for key in ("industry", "category", "subcategory")):
            return None
        return detail
