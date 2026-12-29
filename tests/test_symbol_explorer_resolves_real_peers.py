"""The Symbol Explorer resolves peers from SEC EDGAR and IBKR (bd ReEquity-2oy.4).

Peers come from SEC SIC codes; IBKR contract details add industry detail when
connected; the curated catalog is the fallback; excluded symbols are absent.
Everything runs offline: SEC JSON is served by a fake fetcher keyed on URL and
IBKR is a fake client. Caches live under ``tmp_path``.
"""

from __future__ import annotations

import json
import re

import pytest

from services.ai.auto_lab_orchestrator.symbol_discovery import (
    PEER_MAP,
    SOURCE_CATALOG,
    SOURCE_IBKR,
    SOURCE_SEC,
    discover_symbol_universe,
)
from services.ai.auto_lab_orchestrator.symbol_discovery_reporter import (
    render_symbol_discovery_markdown,
)
from services.research.peers import IbkrContractDetailsLookup, PeerResolver, SecSicPeerIndex
from services.research.peers.sec_sic import (
    SEC_SUBMISSIONS_URL,
    SEC_TICKERS_URL,
    RateLimiter,
    default_cache_path,
)

# SEC company_tickers.json, in SEC's own (size) order. NVDA and AMD share
# SIC 3674 with INTC and a small filer; MSFT is software; GOOG/GOOGL share a CIK.
TICKERS = {
    "0": {"cik_str": 1045810, "ticker": "NVDA", "title": "NVIDIA CORP"},
    "1": {"cik_str": 789019, "ticker": "MSFT", "title": "MICROSOFT CORP"},
    "2": {"cik_str": 1652044, "ticker": "GOOGL", "title": "Alphabet Inc."},
    "3": {"cik_str": 1652044, "ticker": "GOOG", "title": "Alphabet Inc."},
    "4": {"cik_str": 2488, "ticker": "AMD", "title": "ADVANCED MICRO DEVICES INC"},
    "5": {"cik_str": 50863, "ticker": "INTC", "title": "INTEL CORP"},
    "6": {"cik_str": 9999, "ticker": "TINY", "title": "TINY SEMI INC"},
}
SUBMISSIONS = {
    1045810: ("NVIDIA CORP", "3674", "Semiconductors & Related Devices"),
    789019: ("MICROSOFT CORP", "7372", "Services-Prepackaged Software"),
    1652044: ("Alphabet Inc.", "7370", "Services-Computer Programming"),
    2488: ("ADVANCED MICRO DEVICES INC", "3674", "Semiconductors & Related Devices"),
    50863: ("INTEL CORP", "3674", "Semiconductors & Related Devices"),
    9999: ("TINY SEMI INC", "3674", "Semiconductors & Related Devices"),
}


class FakeSec:
    """Serves the fixtures by URL and records every request."""

    def __init__(self, *, down: bool = False) -> None:
        self.down = down
        self.calls: list[str] = []

    def __call__(self, url: str):
        self.calls.append(url)
        if self.down:
            raise ConnectionError("SEC unreachable")
        if url == SEC_TICKERS_URL:
            return TICKERS
        for cik, (name, sic, desc) in SUBMISSIONS.items():
            if url == SEC_SUBMISSIONS_URL.format(cik=cik):
                return {"cik": str(cik), "name": name, "sic": sic, "sicDescription": desc}
        raise AssertionError(f"unexpected URL {url}")


class FakeIB:
    def __init__(self, connected: bool) -> None:
        self.connected = connected

    def isConnected(self) -> bool:  # noqa: N802 - ib_async's name
        return self.connected


class FakeRealTime:
    """Stands in for RealTimeIB: ``.ib`` plus the read-only details method."""

    def __init__(self, connected: bool = True) -> None:
        self.ib = FakeIB(connected)
        self.requested: list[str] = []

    def get_contract_details(self, symbol: str, timeout: float = 10):
        self.requested.append(symbol)
        return {
            "industry": "Technology",
            "category": "Semiconductors",
            "subcategory": "Electronic Compo-Semicon",
            "long_name": symbol,
        }


def _no_wait() -> RateLimiter:
    return RateLimiter(0.0, sleep=lambda _s: None)


def _index(tmp_path, fetcher, **kwargs) -> SecSicPeerIndex:
    return SecSicPeerIndex(
        tmp_path / "sec_sic_cache.json", fetch_json=fetcher, rate_limiter=_no_wait(), **kwargs
    )


def _by_symbol(packet: dict) -> dict[str, dict]:
    return {row["symbol"]: row for row in packet["ranked_candidates"]}


def test_sec_peers_share_the_seed_sic_code_in_size_rank_order(tmp_path):
    peers = _index(tmp_path, FakeSec()).peers("AMD", 10)
    assert [p.symbol for p in peers] == ["NVDA", "INTC", "TINY"]
    assert all(p.sic == "3674" for p in peers)
    assert [p.size_rank for p in peers] == sorted(p.size_rank for p in peers)


def test_a_second_share_class_is_not_its_own_peer(tmp_path):
    # GOOG has GOOGL's CIK, so it is the same filer, not a peer.
    assert _index(tmp_path, FakeSec()).peers("GOOGL", 10) == []


def test_discovery_uses_sec_peers_and_says_so(tmp_path):
    resolver = PeerResolver(_index(tmp_path, FakeSec()))
    packet = discover_symbol_universe("AMD", None, 10, resolver=resolver)
    rows = _by_symbol(packet)
    assert {"NVDA", "INTC", "TINY"} <= set(rows)
    assert rows["INTC"]["data_source"] == SOURCE_SEC
    assert packet["peer_sources"][0]["source"] == SOURCE_SEC
    assert packet["peer_sources"][0]["sic"] == "3674"
    md = render_symbol_discovery_markdown(packet)
    assert "Data source" in md and SOURCE_SEC in md and "SIC 3674" in md


def test_a_cache_hit_avoids_any_fetch(tmp_path):
    first = FakeSec()
    _index(tmp_path, first).peers("AMD", 10)
    assert first.calls, "the first lookup must fetch"
    cache = json.loads((tmp_path / "sec_sic_cache.json").read_text())
    assert cache["tickers"]["fetched_at"] > 0
    assert all(entry["fetched_at"] > 0 for entry in cache["companies"].values())

    second = FakeSec(down=True)
    peers = _index(tmp_path, second).peers("AMD", 10)
    assert [p.symbol for p in peers] == ["NVDA", "INTC", "TINY"]
    assert second.calls == []


def test_refresh_marks_the_cache_stale_and_stale_data_survives_an_outage(tmp_path):
    _index(tmp_path, FakeSec()).peers("AMD", 10)
    down = FakeSec(down=True)
    index = _index(tmp_path, down)
    index.refresh()
    peers = index.peers("AMD", 10)
    assert down.calls, "a refreshed cache must try SEC again"
    assert [p.symbol for p in peers] == ["NVDA", "INTC", "TINY"]


def test_the_rate_limiter_spaces_requests_a_tenth_of_a_second_apart():
    now = [0.0]
    slept: list[float] = []

    def sleep(seconds: float) -> None:
        slept.append(seconds)
        now[0] += seconds

    limiter = RateLimiter(0.1, clock=lambda: now[0], sleep=sleep)
    for _ in range(3):
        limiter.wait()
    assert slept == [pytest.approx(0.1), pytest.approx(0.1)]


def test_the_default_cache_lives_under_the_given_live_root(tmp_path):
    assert default_cache_path(tmp_path).is_relative_to(tmp_path / "data")


def test_ibkr_adds_industry_detail_when_connected(tmp_path):
    client = FakeRealTime(connected=True)
    resolver = PeerResolver(_index(tmp_path, FakeSec()), IbkrContractDetailsLookup(client))
    packet = discover_symbol_universe("AMD", None, 10, resolver=resolver)
    rows = _by_symbol(packet)
    assert packet["ibkr_connected"] is True
    assert set(client.requested) == set(packet["suggested_symbols"])
    assert rows["NVDA"]["data_source"] == f"{SOURCE_SEC}+{SOURCE_IBKR}"
    assert "Electronic Compo-Semicon" in rows["NVDA"]["reason"]
    assert "ibkr:Semiconductors" in rows["NVDA"]["tags"]


def test_ibkr_is_skipped_silently_when_not_connected(tmp_path):
    client = FakeRealTime(connected=False)
    resolver = PeerResolver(_index(tmp_path, FakeSec()), IbkrContractDetailsLookup(client))
    packet = discover_symbol_universe("AMD", None, 10, resolver=resolver)
    assert packet["ibkr_connected"] is False
    assert client.requested == []
    assert all(SOURCE_IBKR not in row["data_source"] for row in packet["ranked_candidates"])
    assert IbkrContractDetailsLookup(None).details("AMD") is None
    # The lookup itself refuses too, not only the discovery caller.
    assert IbkrContractDetailsLookup(client).details("AMD") is None
    assert client.requested == []


def test_a_failing_ibkr_call_is_tried_once_then_given_up():
    class Broken(FakeRealTime):
        def get_contract_details(self, symbol, timeout=10):
            self.requested.append(symbol)
            raise TimeoutError("gateway hung")

    client = Broken()
    lookup = IbkrContractDetailsLookup(client)
    assert lookup.details("AMD") is None
    assert lookup.details("NVDA") is None
    assert client.requested == ["AMD"]


def test_the_catalog_is_the_fallback_when_sec_and_ibkr_both_fail(tmp_path):
    sec = FakeSec(down=True)
    resolver = PeerResolver(_index(tmp_path, sec), IbkrContractDetailsLookup(FakeRealTime(False)))
    packet = discover_symbol_universe("AMD,NVDA", None, 20, resolver=resolver)
    rows = _by_symbol(packet)
    catalog_peers = {peer for peer, _ in PEER_MAP["AMD"]}
    assert catalog_peers & set(rows)
    for peer in catalog_peers & set(rows):
        if peer not in {"AMD", "NVDA"}:
            assert rows[peer]["data_source"] == SOURCE_CATALOG
    assert [s["source"] for s in packet["peer_sources"]] == [SOURCE_CATALOG, SOURCE_CATALOG]
    assert "SEC EDGAR unavailable" in packet["peer_sources"][0]["note"]
    # One failed request per run, not one per seed.
    assert len(sec.calls) == 1


def test_excluded_symbols_are_truly_absent(tmp_path):
    first = discover_symbol_universe("AMD", "mining", 10)
    second = discover_symbol_universe(
        "AMD", "mining", 10, exclude_symbols=first["suggested_symbols"]
    )
    assert set(second["suggested_symbols"]) & set(first["suggested_symbols"]) == {"AMD"}

    everything = discover_symbol_universe("AMD", "mining", 30)
    rest = discover_symbol_universe(
        "AMD", "mining", 30, exclude_symbols=everything["suggested_symbols"]
    )
    assert rest["suggested_symbols"] == ["AMD"]
    assert rest["exhausted"] is True
    assert "No more unseen candidates" in render_symbol_discovery_markdown(rest)


def test_excluded_sec_peers_are_absent_too(tmp_path):
    resolver = PeerResolver(_index(tmp_path, FakeSec()))
    packet = discover_symbol_universe(
        "AMD", None, 10, exclude_symbols="NVDA,INTC", resolver=resolver
    )
    assert not {"NVDA", "INTC"} & set(packet["suggested_symbols"])
    assert "TINY" in packet["suggested_symbols"]


ORDER_LIKE = re.compile(r"order|submit|place|bracket|cancel|trade", re.IGNORECASE)


@pytest.mark.parametrize("cls", [IbkrContractDetailsLookup, PeerResolver])
def test_the_ibkr_lookup_has_no_order_like_attribute(cls):
    assert [name for name in dir(cls) if ORDER_LIKE.search(name)] == []


def test_realtime_contract_details_only_asks_ibkr_for_contract_details():
    from types import SimpleNamespace

    from core.RealTime import RealTimeIB

    class RecordingIB:
        """Any IB call other than reqContractDetails fails the test."""

        def __init__(self) -> None:
            self.contracts: list = []

        def reqContractDetails(self, contract):  # noqa: N802 - ib_async's name
            self.contracts.append(contract)
            return [
                SimpleNamespace(
                    industry="Technology",
                    category="Semiconductors",
                    subcategory="Electronic Compo-Semicon",
                    longName="ADVANCED MICRO DEVICES",
                )
            ]

        def __getattr__(self, name):
            raise AssertionError(f"unexpected IB call: {name}")

    client = RealTimeIB.__new__(RealTimeIB)
    client.ib = RecordingIB()
    client._ib_thread_id = None
    client._runner_thread = None
    detail = client.get_contract_details("amd")
    assert detail == {
        "industry": "Technology",
        "category": "Semiconductors",
        "subcategory": "Electronic Compo-Semicon",
        "long_name": "ADVANCED MICRO DEVICES",
    }
    assert client.ib.contracts[0].symbol == "AMD"
