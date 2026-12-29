"""SEC peers plus IBKR detail, behind one object (bd ReEquity-2oy.4).

The resolver never raises for an unreachable source: it reports what it could
not do in :attr:`PeerLookup.note`, so the caller can fall back to its own
catalog and say why.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from services.research.peers.ibkr_contract_details import IbkrContractDetailsLookup
from services.research.peers.sec_sic import SecPeer, SecSicPeerIndex, SecUnavailable

SOURCE_SEC = "sec_edgar"


@dataclass(frozen=True)
class PeerLookup:
    symbol: str
    #: ``"sec_edgar"`` when SEC supplied the peers, ``""`` when nothing did.
    source: str = ""
    peers: list[SecPeer] = field(default_factory=list)
    sic: str = ""
    sic_description: str = ""
    note: str = ""


class PeerResolver:
    def __init__(
        self,
        sec: SecSicPeerIndex | None = None,
        ibkr: IbkrContractDetailsLookup | None = None,
    ) -> None:
        self._sec = sec
        self._ibkr = ibkr
        self._sec_down = ""

    @property
    def ibkr_connected(self) -> bool:
        return bool(self._ibkr and self._ibkr.is_connected())

    def peers(self, symbol: str, limit: int = 10) -> PeerLookup:
        symbol = str(symbol or "").strip().upper()
        if self._sec is None:
            return PeerLookup(symbol, note="SEC EDGAR lookup is not configured.")
        if self._sec_down:
            return PeerLookup(symbol, note=f"SEC EDGAR unavailable: {self._sec_down}")
        try:
            industry = self._sec.industry(symbol)
            if industry is None:
                return PeerLookup(symbol, note="Not an SEC filer in company_tickers.json.")
            sic = str(industry.get("sic") or "")
            description = str(industry.get("sic_description") or "")
            if not sic:
                return PeerLookup(symbol, note="SEC lists no SIC code for this filer.")
            peers = self._sec.peers(symbol, limit)
        except SecUnavailable as exc:
            # Remembered: one failed request per run, not one per seed.
            self._sec_down = str(exc) or "unreachable"
            return PeerLookup(symbol, note=f"SEC EDGAR unavailable: {self._sec_down}")
        if not peers:
            return PeerLookup(
                symbol,
                sic=sic,
                sic_description=description,
                note=f"No other cached filers with SIC {sic} yet.",
            )
        return PeerLookup(symbol, SOURCE_SEC, peers, sic, description)

    def detail(self, symbol: str) -> dict[str, str] | None:
        if self._ibkr is None:
            return None
        return self._ibkr.details(symbol)
