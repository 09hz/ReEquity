"""The one place Auto Lab turns a symbols input into a list of tickers.

bd ReEquity-2e8. There were five parsers for one concept - the Theme run's,
AI Symbol Discovery's, the main Auto Lab callbacks', the legacy launcher's and
one in each runner CLI - and they disagreed. The loose ones split on commas
and kept whatever was left, so a bracketed or quoted value (a pasted JSON
list, or the trailing ``]`` a controlled React input keeps when the rest of a
paste is dropped) became a "symbol": Theme runs in the owner's catalog record
``symbol=']'`` and ``symbols_json ["]"]``.

``normalize_symbols`` accepts every shape the Symbols box and its callers
produce - a list, a JSON-looking string, comma/semicolon/space separated text,
an empty value - and returns upper-case tickers, de-duplicated, in the given
order. A token that is only punctuation is not a ticker and is dropped, which
is what keeps ``]`` out of the catalog.
"""

from __future__ import annotations

import re
from typing import Any

#: A ticker: a letter, then letters, digits, dots or dashes, 10 at most.
#: Matches the rule AI Symbol Discovery already applied to resolver output.
SYMBOL_PATTERN = re.compile(r"^[A-Z][A-Z0-9.\-]{0,9}$")

#: The Symbols box default, used when a run falls back rather than refusing.
DEFAULT_SYMBOLS_CSV = "AMD,NVDA,MSFT,AAPL,TSLA"

_SEPARATORS = re.compile(r"[,;\s]+")
#: List and quote punctuation a pasted value carries around its tickers.
_WRAPPERS = "[](){}\"'`"


def _tokens(value: Any) -> list[str]:
    """Flatten any accepted input shape into raw, still-dirty tokens."""
    if value is None:
        return []
    if isinstance(value, str):
        return _SEPARATORS.split(value)
    if isinstance(value, (list, tuple, set, frozenset)):
        tokens: list[str] = []
        for item in value:
            tokens.extend(_tokens(item))
        return tokens
    return _SEPARATORS.split(str(value))


def normalize_symbols(value: Any) -> list[str]:
    """Upper-case, de-duplicated tickers from ``value``, in their given order."""
    out: list[str] = []
    for raw in _tokens(value):
        symbol = str(raw).strip().strip(_WRAPPERS).strip().upper()
        if not SYMBOL_PATTERN.match(symbol):
            continue
        if symbol not in out:
            out.append(symbol)
    return out


def symbols_csv(value: Any, default: str = "") -> str:
    """``normalize_symbols`` as the comma-separated text a runner CLI takes."""
    symbols = normalize_symbols(value)
    return ",".join(symbols) if symbols else default
