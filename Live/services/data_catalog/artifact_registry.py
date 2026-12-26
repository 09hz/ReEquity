"""The single source of truth for classifying an artifact file.

Every consumer that needs to know what a file in `Live/data` IS — its module,
its artifact type, its symbol, its theme, its tags — calls into this module.
There is deliberately no second implementation: `services/artifacts/
output_router.py` used to carry its own copy of these heuristics and the two
disagreed about the same file, so a cross-registry query was meaningless.
Measured on 39 representative paths, the two returned a different
`artifact_type` for 15, a different module for 30, a different symbol for 21
and a different theme for 14. See bd ReEquity-5ut.2.

`module` and `artifact_type` are decided together by ONE ordered branch table
(`_classify`), because a consumer that reads both fields as one string depends
on them agreeing — `services/quant_schema/promote_artifacts.py:_category`
does exactly that.
"""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path
import re


SYMBOL_RE = re.compile(r"\b[A-Z]{1,5}(?:\.[A-Z])?\b")

# Returned when no branch recognises the file. Non-empty on purpose: an empty
# module renders as a blank entry in the Data Library's module facet, and 30 of
# 39 measured paths land here.
DEFAULT_MODULE = "data_catalog"


def _lower(path: Path) -> str:
    return "/".join(part.lower() for part in path.parts)


def _classify(path: Path) -> tuple[str, str]:
    """Return `(module, artifact_type)` for one path.

    Ordered most specific first. The order is behaviour: a walk-forward result
    also mentions "backtest", so its branch has to come first.
    """
    low = _lower(path)
    name = path.name.lower()
    ext = path.suffix.lower().lstrip(".")

    if "data/catalog" in low or name.startswith("data_catalog.sqlite"):
        return DEFAULT_MODULE, "catalog_internal"

    if "market_memory" in low or "market-memory" in low:
        if "research_packet" in name or "research-packet" in name:
            return "market_memory", "market_memory_packet"
        if ext == "md" or "report" in low:
            return "market_memory", "market_memory_report"
        return "market_memory", "market_memory_artifact"

    if "auto_lab" in low or "autolab" in low or "auto-lab" in low:
        return "ai_auto_lab", "auto_lab_result"

    if "walk" in low and "forward" in low:
        return "walk_forward", "walk_forward_result"

    if "universe" in low and ("run" in low or "result" in low):
        return "universe_runner", "universe_run"

    if "backtest" in low or "back_test" in low or "back-test" in low:
        return "backtest", "backtest_result"

    if "strategy" in low:
        return "strategy_engine", "strategy_result"

    if "diagnostic" in low or "diag" in low:
        return "diagnostics", "diagnostic_report"

    if "newsroom" in low or "news" in low:
        return "newsroom", "newsroom_export"

    if ext == "md":
        return DEFAULT_MODULE, "markdown_report"
    if ext == "json":
        return DEFAULT_MODULE, "json_export"
    if ext == "csv":
        return DEFAULT_MODULE, "csv_export"
    if ext in {"sqlite", "sqlite3", "db"}:
        return DEFAULT_MODULE, "sqlite_database"
    return DEFAULT_MODULE, "data_file"


def classify_artifact(path: Path) -> str:
    return _classify(path)[1]


def source_module(path: Path) -> str:
    return _classify(path)[0]


# Upper-case words that the symbol pattern matches in file stems but that are
# never the ticker a file is about.
_STEM_NOISE = {"JSON", "CSV", "MD", "DATA", "RUN", "PASS", "WARN", "ERROR", "INFO"}


@lru_cache(maxsize=1)
def known_symbols() -> frozenset[str]:
    """The repo's existing symbol universe, reused rather than re-listed.

    Two lists already exist and neither is a superset of the other: the Auto
    Lab's symbol discovery for the universe runner (its liquid-research hints,
    peer map and theme map) and Market Memory's valid research symbols. A new
    list here would be a third copy of the same concept.

    Imported lazily: ``services.ai`` is heavy, and an import-time edge from the
    catalog into it would make every catalog import pay for the AI stack.
    """
    from services.ai.auto_lab_orchestrator.symbol_discovery import (
        LIQUID_RESEARCH_HINTS,
        PEER_MAP,
        THEME_MAP,
    )
    from services.ai.market_memory.symbol_hygiene import VALID_RESEARCH_SYMBOLS

    universe = set(LIQUID_RESEARCH_HINTS) | set(PEER_MAP) | set(VALID_RESEARCH_SYMBOLS)
    for pairs in (*PEER_MAP.values(), *THEME_MAP.values()):
        universe.update(symbol for symbol, _reason in pairs)
    return frozenset(symbol.upper() for symbol in universe)


def infer_symbol(path: Path) -> str:
    """Best-effort ticker from the file stem, scored rather than first-match.

    Candidates are the upper-case tokens of the stem, and only those
    (bd ReEquity-5ut.15). Casing is the evidence that the file's author meant a
    ticker: the retired second implementation uppercased the whole stem first
    and scored 13 false positives on a 39-path corpus, and accepting lower-case
    tokens that happen to be in the universe would bring that back through the
    words that are also tickers (``cat``, ``now``, ``on``, ``meta``, ``snow``,
    ``gold``). So ``nvda_lowercase.json`` deliberately has no symbol.

    Among the candidates a member of ``known_symbols()`` beats a non-member,
    and the earlier token in the stem breaks ties: ``NOTES_AAPL.md`` is AAPL
    where first-match-wins said NOTES, while an unknown ticker that stands
    alone (``BRK.B_summary.json``) is still found.
    """
    universe = known_symbols()
    best = ""
    best_rank: tuple[int, int] | None = None
    for position, token in enumerate(SYMBOL_RE.findall(path.stem.replace("_", " "))):
        token = token.upper()
        if token in _STEM_NOISE:
            continue
        rank = (0 if token in universe else 1, position)
        if best_rank is None or rank < best_rank:
            best, best_rank = token, rank
    return best


# Activity themes, keyed by the module `_classify` assigned. Capitalised to
# match the sector vocabulary below; the retired implementation emitted these
# in lowercase, which would have put two spellings of one theme in the facet.
_ACTIVITY_THEMES = {
    "market_memory": "Market memory",
    "ai_auto_lab": "Auto lab",
    "walk_forward": "Walk forward",
    "universe_runner": "Universe",
    "backtest": "Backtest",
    "newsroom": "Newsroom",
}


def infer_theme(path: Path) -> str:
    text = path.stem.lower().replace("_", " ").replace("-", " ")
    if "ai infrastructure" in text and "semiconductor" in text:
        return "AI infrastructure semiconductors"
    if "semiconductor" in text:
        return "Semiconductors"
    if "consumer discretionary" in text:
        return "Consumer discretionary"
    if "cyber" in text:
        return "Cybersecurity"
    module, _artifact_type = _classify(path)
    return _ACTIVITY_THEMES.get(module, "")


def tags_for(path: Path, artifact_type: str) -> list[str]:
    low = _lower(path)
    tags = {artifact_type}
    # Canonical tag -> spellings that mean it. A single token list missed
    # `autolab_NVDA_result.json`, which the branch table types as an auto-lab
    # result but which never contains the literal string "auto_lab".
    for tag, aliases in {
        "market_memory": ("market_memory", "market-memory"),
        "research_packet": ("research_packet", "research-packet"),
        "backtest": ("backtest", "back_test", "back-test"),
        "walk_forward": ("walk_forward", "walk-forward"),
        "universe": ("universe",),
        "newsroom": ("newsroom",),
        "diagnostic": ("diagnostic", "diag"),
        "report": ("report",),
        "auto_lab": ("auto_lab", "autolab", "auto-lab"),
    }.items():
        if any(alias in low for alias in aliases):
            tags.add(tag)
    if path.suffix:
        tags.add(path.suffix.lower().lstrip("."))
    return sorted(tags)


def classify_all(path: Path) -> tuple[str, str, str, str]:
    """Return `(module, artifact_type, symbol, theme)` in one call.

    The shape the output router needs. Fields are always strings; a caller that
    stores NULL for "unknown" converts the empty string itself.
    """
    module, artifact_type = _classify(path)
    return module, artifact_type, infer_symbol(path), infer_theme(path)
