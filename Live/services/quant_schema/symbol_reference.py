"""Optional name/exchange enrichment for rows in the ``symbols`` table.

The reference file is gitignored, so a clean clone does not have it. Enrichment
is decoration on the research record: a missing file, a missing symbol or an
unreadable file all mean "no value", never an error and never a placeholder.
"""
from __future__ import annotations

import csv
from pathlib import Path

from services.data_catalog.csv_dialect import sniff_dialect

REFERENCE_RELATIVE_PATH = Path("Live") / "data" / "nasdaq_symbol_names_filled.csv"


def lookup_symbols(repo_root: Path, symbols: list[str]) -> dict[str, dict[str, str | None]]:
    """Return ``{symbol: {"name": ..., "exchange": ...}}`` for symbols in the file.

    One pass over the file per call, so pass every symbol of a capture at once.
    Nothing is cached: captures are rare and the file may appear or change while
    the app runs. ``exchange`` is None unless the file has that column.
    """
    path = Path(repo_root) / REFERENCE_RELATIVE_PATH
    wanted = set(symbols)
    if not wanted or not path.is_file():
        return {}

    found: dict[str, dict[str, str | None]] = {}
    try:
        dialect = sniff_dialect(path)
        with path.open("r", encoding="utf-8-sig", errors="replace", newline="") as handle:
            for raw in csv.DictReader(handle, dialect=dialect):
                row = {str(k).strip().lower(): v for k, v in raw.items() if k is not None}
                symbol = (row.get("symbol") or "").strip().upper()
                if symbol in wanted:
                    found[symbol] = {
                        "name": (row.get("name") or "").strip() or None,
                        "exchange": (row.get("exchange") or "").strip() or None,
                    }
    except Exception as exc:
        print(
            f"[capture] symbol enrichment skipped, could not read {path}: "
            f"{type(exc).__name__}: {exc}",
            flush=True,
        )
        return {}
    return found
