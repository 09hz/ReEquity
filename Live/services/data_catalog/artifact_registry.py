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


def infer_symbol(path: Path) -> str:
    """Best-effort ticker from the file stem.

    Case-SENSITIVE on purpose. The retired second implementation uppercased the
    whole stem first, which turned every lowercase English word into a ticker
    candidate: measured over the same 39 paths it produced 13 false positives
    against this function's 2 (`back_test_QQQ.csv` -> 'BACK', `mm_TSLA.json` ->
    'MM', `BRK.B_summary.json` -> 'BRK'). Both are first-match-wins and neither
    scores candidates against a real ticker universe, which is the remaining
    defect — tracked separately in bd ReEquity-5ut.15, deliberately NOT changed
    here so that unifying the classifiers does not also move every stored
    symbol.
    """
    noise = {"JSON", "CSV", "MD", "DATA", "RUN", "PASS", "WARN", "ERROR", "INFO"}
    for token in SYMBOL_RE.findall(path.stem.replace("_", " ")):
        token = token.upper()
        if token not in noise:
            return token
    return ""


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
