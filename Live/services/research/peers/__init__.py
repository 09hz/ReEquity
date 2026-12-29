"""Industry peers for a ticker: SEC EDGAR SIC codes, IBKR contract details.

bd ReEquity-2oy.4. The Auto Lab's Symbol Explorer used to know peers for five
tickers. This package resolves them from real data instead:

* :mod:`.sec_sic` -- SEC EDGAR is the base. ``company_tickers.json`` maps
  ticker -> CIK; the ``submissions`` endpoint gives each filer's SIC code.
  Peers are filers with the same SIC code. Cached on disk with fetch times.
* :mod:`.ibkr_contract_details` -- when TWS / IB Gateway is connected, IBKR's
  contract details add industry / category / subcategory to a symbol.
  Read-only market data; it never contributes when IBKR is not connected.
* :mod:`.resolver` -- combines the two. Callers fall back to their own
  curated catalog when both come back empty.
"""

from services.research.peers.ibkr_contract_details import IbkrContractDetailsLookup
from services.research.peers.resolver import PeerLookup, PeerResolver
from services.research.peers.sec_sic import SecPeer, SecSicPeerIndex

__all__ = [
    "IbkrContractDetailsLookup",
    "PeerLookup",
    "PeerResolver",
    "SecPeer",
    "SecSicPeerIndex",
]
