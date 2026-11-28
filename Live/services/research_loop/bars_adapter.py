from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any
import csv
import random
from datetime import datetime, timezone


@dataclass
class BarsPayload:
    symbol: str
    timeframe: str
    source_path: str
    row_count: int
    columns: list[str]
    engine_input: Any
    note: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "symbol": self.symbol,
            "timeframe": self.timeframe,
            "source_path": self.source_path,
            "row_count": self.row_count,
            "columns": list(self.columns),
            "note": self.note,
        }


def _repo_root(repo_root: str | Path) -> Path:
    return Path(repo_root).resolve()


def _candidate_csv_paths(repo_root: Path, symbol: str, timeframe: str | None = None) -> list[Path]:
    roots = [
        repo_root / "Live" / "data" / "catalog",
        repo_root / "Live" / "data",
        repo_root / "data",
        repo_root,
    ]
    symbol_lower = str(symbol or "").lower()
    timeframe_lower = str(timeframe or "").lower()

    candidates: list[tuple[int, float, Path]] = []
    for root in roots:
        if not root.exists():
            continue
        for path in root.rglob("*.csv"):
            lower = str(path).lower()
            score = 0
            if symbol_lower and symbol_lower in lower:
                score += 10
            if timeframe_lower and timeframe_lower in lower:
                score += 2
            if "bars" in lower or "ohlcv" in lower or "prices" in lower or "price" in lower:
                score += 3
            try:
                mtime = path.stat().st_mtime
            except Exception:
                mtime = 0.0
            candidates.append((score, mtime, path))

    candidates.sort(key=lambda item: (item[0], item[1]), reverse=True)
    return [item[2] for item in candidates]


def _coerce_float(value: Any, default: float | None = None) -> float | None:
    if value is None:
        return default
    try:
        text = str(value).strip().replace(",", "")
        if text == "":
            return default
        if text.lower() in {"nan", "none", "null"}:
            return default
        return float(text)
    except Exception:
        return default


def _normalize_row(row: dict[str, Any], symbol: str, index: int) -> dict[str, Any] | None:
    lower = {str(k).strip().lower(): v for k, v in row.items()}
    date_value = lower.get("date") or lower.get("datetime") or lower.get("timestamp") or lower.get("time") or index
    open_ = _coerce_float(lower.get("open"))
    high = _coerce_float(lower.get("high"))
    low = _coerce_float(lower.get("low"))
    close = _coerce_float(lower.get("close")) or _coerce_float(lower.get("adj_close")) or _coerce_float(lower.get("adjclose"))
    volume = _coerce_float(lower.get("volume"), 0.0) or 0.0

    if close is None:
        return None

    if open_ is None:
        open_ = close
    if high is None:
        high = max(open_, close)
    if low is None:
        low = min(open_, close)

    return {
        "symbol": str(lower.get("symbol") or symbol).upper(),
        "date": str(date_value),
        "open": float(open_),
        "high": float(high),
        "low": float(low),
        "close": float(close),
        "volume": float(volume),
    }


def _load_csv_rows(path: Path, symbol: str, max_rows: int = 5000) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    with path.open("r", encoding="utf-8-sig", newline="") as handle:
        reader = csv.DictReader(handle)
        if not reader.fieldnames:
            return rows

        for index, raw_row in enumerate(reader):
            if len(rows) >= max_rows:
                break
            row = _normalize_row(raw_row, symbol=symbol, index=index)
            if row is None:
                continue
            if row["symbol"] and row["symbol"].upper() != str(symbol).upper():
                if "symbol" in {str(k).lower() for k in raw_row.keys()}:
                    continue
            rows.append(row)
    return rows


def _synthetic_rows(symbol: str, timeframe: str, count: int = 250) -> list[dict[str, Any]]:
    seed = sum(ord(ch) for ch in f"{symbol}|{timeframe}")
    rng = random.Random(seed)
    price = 100.0 + (seed % 75)
    rows: list[dict[str, Any]] = []
    base_date = datetime(2020, 1, 1, tzinfo=timezone.utc)

    for idx in range(count):
        drift = 0.05 + (rng.random() - 0.5) * 1.8
        open_ = price
        close = max(1.0, price * (1.0 + drift / 100.0))
        high = max(open_, close) * (1.0 + rng.random() * 0.02)
        low = min(open_, close) * (1.0 - rng.random() * 0.02)
        volume = 1_000_000 + int(rng.random() * 500_000)
        rows.append(
            {
                "symbol": str(symbol).upper(),
                "date": f"{base_date.date().isoformat()}_{idx}",
                "open": round(open_, 4),
                "high": round(high, 4),
                "low": round(low, 4),
                "close": round(close, 4),
                "volume": volume,
            }
        )
        price = close
    return rows


def _rows_to_engine_frame(rows: list[dict[str, Any]]) -> Any:
    """Build the DataFrame that ``BackTestEngine.run`` actually consumes.

    bd ReEquity-7ti.1 (D1). This replaced a dict payload
    ``{symbol, timeframe, source_path, note, rows: [...]}``, which the engine
    could never accept: ``run()`` calls ``bars.empty`` and ``_clean_bars``, and
    the latter raises ``ValueError`` on a missing open/high/low/close column.
    The dict form is deliberately GONE rather than kept alongside this one —
    two representations of one concept is the defect AGENTS.md rule 6 forbids,
    and the metadata it carried lives on ``BarsPayload`` already.

    A ``time`` column is supplied because ``_clean_bars`` treats it specially
    (it parses and drops NaT rows), and because ``BacktestTrade`` records
    entry/exit times that are otherwise meaningless.
    """
    import pandas as pd

    frame = pd.DataFrame(rows)
    if frame.empty:
        return frame

    if "date" in frame.columns:
        parsed = pd.to_datetime(frame["date"], errors="coerce", format="mixed")
        # Synthetic rows use a non-date label ("2020-01-01_3"), so fall back to
        # a positional index rather than handing the engine a column of NaT
        # that _clean_bars would silently drop every row for.
        frame["time"] = parsed if parsed.notna().all() else range(len(frame))
    else:
        frame["time"] = range(len(frame))

    return frame


def build_engine_bars(
    repo_root: str | Path,
    symbol: str,
    timeframe: str = "1d",
    max_rows: int = 5000,
    allow_synthetic: bool = False,
) -> BarsPayload | None:
    """Load real bars for ``symbol``, or return None.

    bd ReEquity-7ti.6 (D4). ``allow_synthetic`` defaults to FALSE and the
    function returns ``None`` when no CSV is found. It previously fell back to
    ``_synthetic_rows`` — a seeded random walk — without being asked, and the
    caller then labelled the backtest of those invented prices
    ``evaluation_source='real_backtest_engine_adapter'`` with ``data_quality``
    0.94, the project's highest confidence rating. Measured against the real
    repo root, synthetic was the DEFAULT outcome for AMD, not an edge case.

    Returning None rather than an empty payload is deliberate: it makes the
    no-data case impossible for a caller to use by accident, which is what the
    old silent fallback allowed.

    ``allow_synthetic=True`` remains available for fixtures and demos, and the
    result is always marked ``note='synthetic_fallback'`` so no caller can
    mistake it for ``loaded_from_csv``.
    """
    repo = _repo_root(repo_root)
    symbol = str(symbol or "").strip().upper()
    timeframe = str(timeframe or "1d").strip().lower()

    for path in _candidate_csv_paths(repo, symbol=symbol, timeframe=timeframe):
        try:
            rows = _load_csv_rows(path, symbol=symbol, max_rows=max_rows)
        except Exception:
            continue

        if rows:
            return BarsPayload(
                symbol=symbol,
                timeframe=timeframe,
                source_path=str(path),
                row_count=len(rows),
                columns=list(rows[0].keys()),
                engine_input=_rows_to_engine_frame(rows),
                note="loaded_from_csv",
            )

    if not allow_synthetic:
        return None

    rows = _synthetic_rows(symbol=symbol, timeframe=timeframe, count=min(max_rows, 250))
    return BarsPayload(
        symbol=symbol,
        timeframe=timeframe,
        source_path="synthetic",
        row_count=len(rows),
        columns=list(rows[0].keys()) if rows else [],
        engine_input=_rows_to_engine_frame(rows),
        note="synthetic_fallback",
    )


def build_engine_bars_input(
    repo_root: str | Path,
    symbol: str,
    timeframe: str = "1d",
    allow_synthetic: bool = False,
) -> Any:
    """The engine-ready DataFrame alone, or None when there is no real data."""
    payload = build_engine_bars(
        repo_root=repo_root,
        symbol=symbol,
        timeframe=timeframe,
        allow_synthetic=allow_synthetic,
    )
    return payload.engine_input if payload is not None else None
