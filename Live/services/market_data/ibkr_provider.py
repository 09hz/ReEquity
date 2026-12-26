from __future__ import annotations

from datetime import date, datetime
from typing import Any, Callable, Optional

import pandas as pd

from services.market_data.base import MarketDataProvider


# Research code (Auto Lab, CSV bar caches) names timeframes "1d"/"1h"/"5m";
# RealTimeIB only accepts the IB bar-size strings in core.RealTime.TIMEFRAME_MAP
# ("1 day", "1 hour", "5 mins", ...) and raises on anything else. Names that are
# already IB bar sizes pass through unchanged.
_RESEARCH_TO_IB_TIMEFRAME = {
    "1d": "1 day",
    "d": "1 day",
    "day": "1 day",
    "daily": "1 day",
    "1h": "1 hour",
    "60m": "1 hour",
    "hour": "1 hour",
    "15m": "15 mins",
    "5m": "5 mins",
    "1m": "1 min",
}


def ib_timeframe(timeframe: str) -> str:
    """Return the IB bar-size name for a research-style timeframe."""
    text = str(timeframe or "").strip()
    return _RESEARCH_TO_IB_TIMEFRAME.get(text.lower(), text)


class IBKRMarketDataProvider(MarketDataProvider):
    """
    Thin adapter around the existing RealTimeIB class.

    This keeps IBKR behavior centralized while allowing ReplayService and
    BarViewService to depend on MarketDataProvider instead of RealTimeIB.
    """

    name = "ibkr"

    def __init__(self, rt):
        self.rt = rt

    def sanitize_symbol(self, symbol: str) -> str:
        return self.rt._sanitize_symbol(symbol)

    def request_symbol(self, symbol: str) -> None:
        self.rt.request_symbol(self.sanitize_symbol(symbol))

    def get_company_name(self, symbol: str) -> str:
        return self.rt.get_company_name(self.sanitize_symbol(symbol))

    def get_symbol_options(self) -> list[dict]:
        return self.rt.get_symbol_options()

    def get_snapshot(self, symbol: str, timeframe: str = "1 min"):
        return self.rt.get_snapshot(self.sanitize_symbol(symbol), timeframe)

    def get_history(
        self,
        symbol: str,
        timeframe: str = "1 min",
        start: Optional[date | datetime | str] = None,
        end: Optional[date | datetime | str] = None,
    ) -> pd.DataFrame:
        symbol = self.sanitize_symbol(symbol)
        timeframe = ib_timeframe(timeframe)

        if start is not None and end is not None:
            return self.rt.load_history_range(symbol, timeframe, start, end)

        return self.rt.load_history(symbol, timeframe)


class OnDemandIBKRHistoryProvider(MarketDataProvider):
    """
    Historical-bars-only IBKR provider that owns its own connection.

    For processes that cannot share the Dash app's RealTimeIB - the Auto Lab
    runners are launched as subprocesses. Nothing connects until the first
    get_history() call, so a run whose bars are all cached locally never
    touches TWS/IB Gateway. A failed connection is remembered: later symbols in
    the same run fail fast instead of each waiting out the connect timeout.

    Market data only. There are deliberately no order methods here (AGENTS.md).
    """

    name = "ibkr"

    def __init__(
        self,
        *,
        host: str,
        port: int,
        client_id: int,
        connect_timeout: float,
        rt_factory: Callable[..., Any] | None = None,
    ):
        self.host = host
        self.port = port
        self.client_id = client_id
        self.connect_timeout = connect_timeout
        self._rt_factory = rt_factory
        self._rt: Any | None = None
        self._connect_error: str = ""

    @property
    def connected(self) -> bool:
        return self._rt is not None

    def sanitize_symbol(self, symbol: str) -> str:
        from core.RealTime import RealTimeIB

        return RealTimeIB._sanitize_symbol(symbol)

    def _connected_rt(self) -> Any:
        if self._rt is not None:
            return self._rt
        if self._connect_error:
            raise ConnectionError(self._connect_error)

        factory = self._rt_factory
        if factory is None:
            from core.RealTime import RealTimeIB

            factory = RealTimeIB

        rt = None
        try:
            rt = factory(
                host=self.host,
                port=self.port,
                client_id=self.client_id,
                connect_timeout=self.connect_timeout,
            )
            rt.connect()
        except Exception as exc:
            self._connect_error = (
                f"IBKR not reachable at {self.host}:{self.port} "
                f"(client id {self.client_id}): {exc.__class__.__name__}: {exc}"
            )
            if rt is not None:
                try:
                    rt.disconnect()
                except Exception:
                    pass
            raise ConnectionError(self._connect_error) from exc

        self._rt = rt
        return rt

    def get_history(
        self,
        symbol: str,
        timeframe: str = "1 min",
        start: Optional[date | datetime | str] = None,
        end: Optional[date | datetime | str] = None,
    ) -> pd.DataFrame:
        return IBKRMarketDataProvider(self._connected_rt()).get_history(
            symbol=symbol,
            timeframe=timeframe,
            start=start,
            end=end,
        )

    def close(self) -> None:
        rt, self._rt = self._rt, None
        if rt is not None:
            rt.disconnect()
