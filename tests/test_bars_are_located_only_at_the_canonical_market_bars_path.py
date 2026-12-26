"""Bars for a symbol live at Live/data/market_bars/<SYMBOL>_<TF>.csv and nowhere else.

bd ReEquity-7ti.9 (AGENTS.md rule 6). Two mechanisms used to locate bars, and
both matched file NAMES against the ticker as a substring:

* the Research Loop (``bars_adapter``) rglobbed every CSV under the repo and
  ranked any path containing the symbol, so ``amd_peer_comparison.csv`` -- a
  table of OTHER tickers' closes -- was handed to the engine as AMD's history;
* Auto Lab (``find_local_bars_csv``) globbed ``*<SYMBOL>*.csv``, so symbol
  ``A`` was given ``AMD_1d.csv``.

Both now resolve through ``find_local_bars_csv``, which knows exactly one
path. All tests use ``tmp_path`` as the repo root and are offline: the
Research Loop must never download, and ``yfinance`` is a recording fake.
"""
from __future__ import annotations

import sys
import types

import pytest

from services.ai.auto_lab_orchestrator.bars_bootstrapper import (
    bootstrap_bars_csv,
    find_local_bars_csv,
    output_csv_path,
)
from services.research_loop.bars_adapter import build_engine_bars

BARS = (
    "date,open,high,low,close,volume\n"
    "2024-01-02,100,102,99,101,1000\n"
    "2024-01-03,101,103,100,102,1100\n"
    "2024-01-04,102,104,101,103,1200\n"
)


def _write(path, text=BARS):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


@pytest.fixture
def recording_yfinance(monkeypatch):
    module = types.ModuleType("yfinance")
    module.calls = []

    def download(**kwargs):
        module.calls.append(kwargs)
        raise AssertionError("bars lookup reached yfinance")

    module.download = download
    monkeypatch.setitem(sys.modules, "yfinance", module)
    return module


def test_research_loop_does_not_backtest_a_csv_that_merely_mentions_the_symbol(tmp_path):
    # Has a close column and "amd" in its name: the old scorer's +10 match.
    _write(
        tmp_path / "Live" / "data" / "reports" / "amd_peer_comparison.csv",
        "ticker,close\nNVDA,500\nINTC,30\n",
    )

    assert build_engine_bars(repo_root=tmp_path, symbol="AMD", timeframe="1d") is None


def test_research_loop_ignores_real_bars_outside_market_bars(tmp_path):
    for misplaced in (
        tmp_path / "Live" / "data" / "catalog" / "AMD_1d_bars.csv",
        tmp_path / "Live" / "data" / "AMD_1d.csv",
        tmp_path / "data" / "AMD_1d.csv",
    ):
        _write(misplaced)

    assert build_engine_bars(repo_root=tmp_path, symbol="AMD", timeframe="1d") is None


def test_auto_lab_does_not_give_one_symbol_another_symbols_bars(tmp_path, recording_yfinance):
    _write(output_csv_path(tmp_path, "AMD", "1d"))

    assert find_local_bars_csv(tmp_path, "A", "1d") is None
    with pytest.raises(FileNotFoundError):
        bootstrap_bars_csv(tmp_path, "A", allow_yfinance=False)


def test_research_loop_and_auto_lab_resolve_the_same_file(tmp_path):
    canonical = _write(output_csv_path(tmp_path / "Live", "AMD", "1d"))
    # A decoy that would have outscored it under the old ranking (newer, and
    # "bars" + symbol + timeframe in the path).
    _write(tmp_path / "Live" / "data" / "catalog" / "AMD_1d_bars.csv")

    payload = build_engine_bars(repo_root=tmp_path, symbol="amd", timeframe="1d")

    assert payload is not None
    assert payload.source_path == str(canonical)
    assert find_local_bars_csv(tmp_path / "Live", "AMD", "1d") == canonical


def test_an_empty_canonical_file_counts_as_no_bars(tmp_path):
    _write(output_csv_path(tmp_path / "Live", "AMD", "1d"), "date,open,high,low,close,volume\n")

    assert find_local_bars_csv(tmp_path / "Live", "AMD", "1d") is None
    assert build_engine_bars(repo_root=tmp_path, symbol="AMD", timeframe="1d") is None


def test_research_loop_never_downloads_missing_bars(tmp_path, recording_yfinance):
    assert build_engine_bars(repo_root=tmp_path, symbol="AMD", timeframe="1d") is None
    assert recording_yfinance.calls == []
    assert not (tmp_path / "Live" / "data" / "market_bars").exists()
