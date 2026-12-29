"""Auto Lab Symbol Explorer: seeds -> a research universe to test.

Peers come from real data when it is available (bd ReEquity-2oy.4):

1. SEC EDGAR -- filers with the seed's SIC code, ranked by SEC's size order
   (``services.research.peers.sec_sic`` documents the ranking).
2. IBKR contract details -- when TWS / Gateway is connected, every suggested
   symbol gains IBKR's industry / category / subcategory.
3. ``PEER_MAP`` -- the curated catalog below, used for a seed only when SEC
   supplied no peers for it (SEC unreachable, ETF, non-filer).

Themes still match the curated ``THEME_MAP``. Every candidate carries a
``data_source`` naming where it came from, and the report shows it.

Without a ``resolver`` this module is pure and offline: catalog only.
"""

from __future__ import annotations

from dataclasses import dataclass, asdict, replace
import re
from typing import TYPE_CHECKING, Any

from services.ai.auto_lab_orchestrator.models import local_now_iso, utc_now_iso

if TYPE_CHECKING:
    from services.research.peers.resolver import PeerResolver

SOURCE_SEED = "user seed"
SOURCE_SEC = "SEC EDGAR"
SOURCE_IBKR = "IBKR"
SOURCE_CATALOG = "fallback catalog"


@dataclass(frozen=True)
class SymbolCandidate:
    symbol: str
    score: float
    reason: str
    source: str
    tags: list[str]
    #: Where the suggestion came from: SOURCE_SEED / SOURCE_SEC / SOURCE_CATALOG,
    #: with "+IBKR" appended when IBKR added detail.
    data_source: str = SOURCE_CATALOG

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


PEER_MAP: dict[str, list[tuple[str, str]]] = {
    "AMD": [
        ("NVDA", "AI accelerator / GPU peer"),
        ("AVGO", "large-cap semiconductor peer"),
        ("QCOM", "semiconductor and edge compute peer"),
        ("MU", "memory cycle exposure"),
        ("INTC", "CPU / data-center chip peer"),
        ("TSM", "semiconductor foundry exposure"),
        ("ASML", "semiconductor equipment exposure"),
        ("MRVL", "data-center semiconductor peer"),
        ("SMH", "semiconductor ETF benchmark"),
        ("SOXX", "semiconductor ETF benchmark"),
    ],
    "NVDA": [
        ("AMD", "GPU / AI accelerator peer"),
        ("AVGO", "AI infrastructure semiconductor peer"),
        ("TSM", "semiconductor foundry exposure"),
        ("ASML", "semiconductor equipment exposure"),
        ("MU", "memory / AI infrastructure exposure"),
        ("MRVL", "data-center semiconductor peer"),
        ("ARM", "CPU architecture / AI edge exposure"),
        ("SMH", "semiconductor ETF benchmark"),
        ("SOXX", "semiconductor ETF benchmark"),
    ],
    "MSFT": [
        ("AAPL", "mega-cap technology peer"),
        ("GOOGL", "cloud / AI platform peer"),
        ("AMZN", "cloud platform peer"),
        ("META", "AI / digital advertising peer"),
        ("ORCL", "enterprise software / cloud peer"),
        ("CRM", "enterprise software peer"),
        ("IGV", "software ETF benchmark"),
        ("XLK", "technology sector ETF benchmark"),
    ],
    "AAPL": [
        ("MSFT", "mega-cap technology peer"),
        ("GOOGL", "mega-cap technology peer"),
        ("AMZN", "mega-cap technology peer"),
        ("META", "mega-cap technology peer"),
        ("QCOM", "device semiconductor supplier exposure"),
        ("TSM", "device supply-chain exposure"),
        ("XLK", "technology sector ETF benchmark"),
    ],
    "TSLA": [
        ("RIVN", "electric vehicle peer"),
        ("GM", "auto manufacturer benchmark"),
        ("F", "auto manufacturer benchmark"),
        ("NIO", "EV peer with higher risk"),
        ("LCID", "EV peer with higher risk"),
        ("XLY", "consumer discretionary benchmark"),
    ],
}

THEME_MAP: dict[str, list[tuple[str, str]]] = {
    "semiconductor": [
        ("AMD", "semiconductor theme seed"),
        ("NVDA", "AI semiconductor leader"),
        ("AVGO", "large-cap semiconductor / AI infrastructure"),
        ("QCOM", "mobile and edge semiconductor"),
        ("MU", "memory cycle"),
        ("TSM", "foundry exposure"),
        ("ASML", "equipment exposure"),
        ("MRVL", "data-center semiconductor"),
        ("SMH", "semiconductor ETF benchmark"),
        ("SOXX", "semiconductor ETF benchmark"),
    ],
    "chip": [
        ("AMD", "chip theme"),
        ("NVDA", "chip theme"),
        ("AVGO", "chip theme"),
        ("QCOM", "chip theme"),
        ("MU", "chip theme"),
        ("SMH", "chip ETF benchmark"),
    ],
    "ai": [
        ("NVDA", "AI infrastructure bellwether"),
        ("AMD", "AI accelerator exposure"),
        ("MSFT", "AI platform / cloud exposure"),
        ("GOOGL", "AI platform exposure"),
        ("META", "AI and ad-tech exposure"),
        ("AVGO", "AI networking / custom silicon exposure"),
        ("TSM", "AI chip foundry exposure"),
        ("ARM", "AI edge architecture exposure"),
        ("SMH", "AI semiconductor basket"),
        ("XLK", "technology benchmark"),
    ],
    "cloud": [
        ("MSFT", "cloud platform"),
        ("AMZN", "cloud platform"),
        ("GOOGL", "cloud platform"),
        ("ORCL", "enterprise cloud"),
        ("CRM", "enterprise software cloud"),
        ("SNOW", "cloud data platform"),
        ("IGV", "software ETF benchmark"),
    ],
    "software": [
        ("MSFT", "software mega-cap"),
        ("ORCL", "enterprise software"),
        ("CRM", "enterprise software"),
        ("ADBE", "creative software"),
        ("NOW", "workflow software"),
        ("PANW", "security software"),
        ("IGV", "software ETF benchmark"),
    ],
    "cyber": [
        ("PANW", "cybersecurity large cap"),
        ("CRWD", "endpoint security"),
        ("ZS", "zero-trust security"),
        ("FTNT", "network security"),
        ("OKTA", "identity security"),
        ("HACK", "cybersecurity ETF benchmark"),
    ],
    "energy": [
        ("XOM", "integrated energy"),
        ("CVX", "integrated energy"),
        ("COP", "energy producer"),
        ("SLB", "oilfield services"),
        ("XLE", "energy sector ETF benchmark"),
    ],
    "financial": [
        ("JPM", "banking benchmark"),
        ("BAC", "banking benchmark"),
        ("GS", "capital markets benchmark"),
        ("MS", "capital markets benchmark"),
        ("XLF", "financial sector ETF benchmark"),
    ],
    "health": [
        ("UNH", "managed care"),
        ("LLY", "pharma / obesity drug exposure"),
        ("JNJ", "healthcare large cap"),
        ("MRK", "pharma large cap"),
        ("XLV", "healthcare ETF benchmark"),
    ],
    "defense": [
        ("LMT", "defense prime"),
        ("RTX", "defense / aerospace"),
        ("NOC", "defense prime"),
        ("GD", "defense prime"),
        ("ITA", "aerospace and defense ETF benchmark"),
    ],
    "ev": [
        ("TSLA", "EV benchmark"),
        ("RIVN", "EV peer"),
        ("GM", "auto benchmark"),
        ("F", "auto benchmark"),
        ("XLY", "consumer discretionary benchmark"),
    ],
    "mining": [
        ("FCX", "copper and diversified mining exposure"),
        ("NEM", "gold mining exposure"),
        ("GOLD", "gold mining exposure"),
        ("RIO", "diversified global mining exposure"),
        ("BHP", "diversified global mining exposure"),
        ("SCCO", "copper mining exposure"),
        ("XME", "metals and mining ETF benchmark"),
        ("GDX", "gold miners ETF benchmark"),
    ],
    "materials": [
        ("LIN", "industrial gases and materials exposure"),
        ("APD", "industrial gases exposure"),
        ("FCX", "copper and materials exposure"),
        ("NEM", "gold and materials exposure"),
        ("SHW", "specialty materials exposure"),
        ("ECL", "specialty chemicals exposure"),
        ("XLB", "materials sector ETF benchmark"),
    ],
}


LIQUID_RESEARCH_HINTS = {
    "SPY", "QQQ", "DIA", "IWM", "XLK", "XLF", "XLE", "XLV", "XLY", "SMH", "SOXX", "IGV", "HACK", "ITA",
    "AAPL", "MSFT", "NVDA", "AMD", "AMZN", "GOOGL", "META", "TSLA", "AVGO", "QCOM", "MU", "INTC", "TSM", "ASML",
    "MRVL", "ARM", "ORCL", "CRM", "ADBE", "NOW", "PANW", "CRWD", "JPM", "BAC", "GS", "MS", "XOM", "CVX", "UNH",
    "LLY", "JNJ", "MRK", "LMT", "RTX", "NOC", "GD", "RIVN", "GM", "F", "FCX", "NEM", "GOLD", "RIO",
    "BHP", "SCCO", "XME", "GDX", "LIN", "APD", "SHW", "ECL", "XLB",
}


# Broad research universe: every name the app treats as a recognised ticker.
# Discovery does not rank by it; the Data Library's symbol inference
# (services.data_catalog.artifact_registry.known_symbols) unions it with the
# hints and maps above, so a file named for any of these is catalogued under it.
VALID_RESEARCH_SYMBOLS = {
    "SPY", "QQQ", "DIA", "IWM", "VTI", "VOO",
    "XLK", "XLF", "XLE", "XLV", "XLY", "XLI", "XLP", "XLU", "XLB", "XLRE", "XLC",
    "SMH", "SOXX", "IGV", "HACK", "ITA", "ARKK",
    "AAPL", "MSFT", "NVDA", "AMZN", "GOOGL", "GOOG", "META", "TSLA", "ORCL", "CRM", "ADBE", "NOW", "SNOW",
    "AMD", "AVGO", "QCOM", "MU", "INTC", "TSM", "ASML", "MRVL", "ARM", "LRCX", "KLAC", "AMAT", "NXPI", "MCHP", "ADI", "TXN", "ON",
    "PANW", "CRWD", "ZS", "FTNT", "OKTA",
    "JPM", "BAC", "GS", "MS", "WFC", "C", "BLK",
    "XOM", "CVX", "COP", "SLB", "EOG", "OXY",
    "UNH", "LLY", "JNJ", "MRK", "PFE", "ABBV", "TMO",
    "LMT", "RTX", "NOC", "GD", "BA", "CAT", "DE",
    "RIVN", "GM", "F", "NIO", "LCID", "DIS", "WMT", "COST", "HD",
}


def normalize_symbols(value: str | list[str] | None) -> list[str]:
    if isinstance(value, list):
        raw_tokens = value
    else:
        raw_tokens = re.split(r"[,;\s]+", value or "")

    out: list[str] = []
    for raw in raw_tokens:
        symbol = str(raw).strip().upper()
        if not symbol:
            continue
        if not re.match(r"^[A-Z][A-Z0-9.\-]{0,9}$", symbol):
            continue
        out.append(symbol)
    return list(dict.fromkeys(out))


def _theme_tokens(theme: str | None) -> list[str]:
    text = (theme or "").lower()
    tokens = []
    for key in THEME_MAP:
        if key in text:
            tokens.append(key)
    if "artificial intelligence" in text and "ai" not in tokens:
        tokens.append("ai")
    if "semiconductors" in text and "semiconductor" not in tokens:
        tokens.append("semiconductor")
    return list(dict.fromkeys(tokens))


def _add_candidate(
    bucket: dict[str, SymbolCandidate],
    symbol: str,
    score: float,
    reason: str,
    source: str,
    tags: list[str],
    data_source: str = SOURCE_CATALOG,
) -> None:
    symbol = symbol.upper()
    liquidity_bonus = 0.10 if symbol in LIQUID_RESEARCH_HINTS else 0.0
    final_score = round(score + liquidity_bonus, 4)

    if symbol in bucket:
        old = bucket[symbol]
        merged_tags = list(dict.fromkeys([*old.tags, *tags]))
        merged_reason = old.reason
        if reason not in merged_reason:
            merged_reason = f"{old.reason}; {reason}"
        merged_sources = list(dict.fromkeys([*old.data_source.split("+"), data_source]))
        bucket[symbol] = SymbolCandidate(
            symbol=symbol,
            score=round(max(old.score, final_score) + 0.03, 4),
            reason=merged_reason,
            source=f"{old.source}+{source}",
            tags=merged_tags,
            data_source="+".join(merged_sources),
        )
    else:
        bucket[symbol] = SymbolCandidate(
            symbol=symbol,
            score=final_score,
            reason=reason,
            source=source,
            tags=list(dict.fromkeys(tags)),
            data_source=data_source,
        )


def _with_ibkr_detail(item: SymbolCandidate, detail: dict[str, str]) -> SymbolCandidate:
    path = " / ".join(
        detail[key] for key in ("industry", "category", "subcategory") if detail.get(key)
    )
    tags = [*item.tags, "ibkr_industry"]
    if detail.get("category"):
        tags.append(f"ibkr:{detail['category']}")
    return replace(
        item,
        reason=f"{item.reason}; IBKR industry: {path}.",
        tags=list(dict.fromkeys(tags)),
        data_source=f"{item.data_source}+{SOURCE_IBKR}",
    )


def _add_seed_peers(
    candidates: dict[str, SymbolCandidate],
    seed: str,
    max_symbols: int,
    resolver: PeerResolver | None,
) -> dict[str, Any]:
    """Add ``seed``'s peers; return what was used, for the report."""
    note = "No live peer source configured."
    if resolver is not None:
        lookup = resolver.peers(seed, max_symbols)
        note = lookup.note
        if lookup.peers:
            industry = f"SIC {lookup.sic} ({lookup.sic_description or 'no description'})"
            for index, peer in enumerate(lookup.peers):
                # The resolver's order is SEC's size rank; a small decay keeps
                # it from being re-sorted alphabetically among equal scores.
                _add_candidate(
                    candidates,
                    peer.symbol,
                    0.82 - 0.004 * index,
                    f"Same SEC {industry} as {seed}: {peer.name}, SEC size rank #{peer.size_rank}.",
                    f"sec_sic:{seed}",
                    ["peer", "related_universe", f"sic:{lookup.sic}"],
                    SOURCE_SEC,
                )
            return {
                "seed": seed,
                "source": SOURCE_SEC,
                "sic": lookup.sic,
                "sic_description": lookup.sic_description,
                "peer_count": len(lookup.peers),
                "note": "",
            }

    catalog = PEER_MAP.get(seed, [])
    for catalog_peer, reason in catalog:
        _add_candidate(
            candidates,
            catalog_peer,
            0.82,
            f"Peer/benchmark related to {seed}: {reason}.",
            f"peer:{seed}",
            ["peer", "related_universe"],
            SOURCE_CATALOG,
        )
    return {
        "seed": seed,
        "source": SOURCE_CATALOG if catalog else "none",
        "sic": "",
        "sic_description": "",
        "peer_count": len(catalog),
        "note": note,
    }


def discover_symbol_universe(
    seed_symbols: str | list[str] | None,
    theme: str | None = None,
    max_symbols: int = 10,
    exclude_symbols: str | list[str] | None = None,
    resolver: PeerResolver | None = None,
) -> dict[str, Any]:
    """Suggest up to ``max_symbols`` symbols (seeds always kept, plus one more).

    ``exclude_symbols`` are never suggested, even when that leaves the page
    short; ``exhausted`` in the result says so. Seeds are exempt: a symbol the
    user typed as a seed is kept even if it was also excluded.
    """
    seeds = normalize_symbols(seed_symbols)
    excluded = set(normalize_symbols(exclude_symbols)) - set(seeds)
    max_symbols = max(1, min(int(max_symbols or 10), 30))

    candidates: dict[str, SymbolCandidate] = {}
    peer_sources: list[dict[str, Any]] = []

    for seed in seeds:
        _add_candidate(
            candidates,
            seed,
            1.00,
            "Seed symbol supplied by user.",
            "seed",
            ["seed", "user_supplied"],
            SOURCE_SEED,
        )
        peer_sources.append(_add_seed_peers(candidates, seed, max_symbols, resolver))

    theme_hits = _theme_tokens(theme)
    for token in theme_hits:
        for symbol, reason in THEME_MAP.get(token, []):
            _add_candidate(
                candidates,
                symbol,
                0.72,
                f"Theme match `{token}`: {reason}.",
                f"theme:{token}",
                ["theme_match", token],
                SOURCE_CATALOG,
            )

    if not candidates:
        for symbol, reason in THEME_MAP["semiconductor"][:max_symbols]:
            _add_candidate(
                candidates,
                symbol,
                0.55,
                f"Default research universe fallback: {reason}.",
                "default",
                ["default", "research_universe"],
                SOURCE_CATALOG,
            )

    ranked_all = sorted(
        candidates.values(),
        key=lambda c: (-c.score, c.symbol),
    )
    seed_rows = [item for item in ranked_all if item.symbol in seeds]
    theme_rows = [item for item in ranked_all if "theme_match" in item.tags and item.symbol not in seeds]
    other_rows = [item for item in ranked_all if item.symbol not in seeds and item not in theme_rows]

    selected = list(seed_rows)
    selection_limit = max(max_symbols, len(selected) + 1)

    for item in [*theme_rows, *other_rows]:
        if len(selected) >= selection_limit:
            break
        if item.symbol in excluded or item.symbol in {row.symbol for row in selected}:
            continue
        selected.append(item)
    ranked = selected[:selection_limit]
    exhausted = len(ranked) < selection_limit

    ibkr_connected = bool(resolver is not None and resolver.ibkr_connected)
    if ibkr_connected and resolver is not None:
        enriched = []
        for item in ranked:
            detail = resolver.detail(item.symbol)
            enriched.append(_with_ibkr_detail(item, detail) if detail else item)
        ranked = enriched

    suggested_symbols = [item.symbol for item in ranked]

    return {
        "schema_version": "auto_lab_symbol_discovery_v22_3",
        "generated_at": local_now_iso(),
        "generated_at_utc": utc_now_iso(),
        "mode": "research_simulation_only",
        "seed_symbols": seeds,
        "theme": theme or "",
        "theme_hits": theme_hits,
        "max_symbols": max_symbols,
        "excluded_symbols": sorted(excluded),
        "suggested_symbols": suggested_symbols,
        "ranked_candidates": [item.to_dict() for item in ranked],
        "peer_sources": peer_sources,
        "ibkr_connected": ibkr_connected,
        "exhausted": exhausted,
        "safety_note": "Symbols are suggested for research/testing only. This is not a buy/sell recommendation.",
    }
