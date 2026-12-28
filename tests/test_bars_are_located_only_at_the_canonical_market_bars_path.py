"""Bars for a symbol live at Live/data/market_bars/<SYMBOL>_<TF>.csv and nowhere else.

bd ReEquity-7ti.9 (AGENTS.md rule 6). Two mechanisms used to locate bars, and
both matched file NAMES against the ticker as a substring:

* the Research Loop's ``bars_adapter`` (deleted since; bd ReEquity-3d0.7)
  rglobbed every CSV under the repo and ranked any path containing the
  symbol, so ``amd_peer_comparison.csv`` -- a table of OTHER tickers' closes --
  was handed to the engine as AMD's history;
* Auto Lab (``find_local_bars_csv``) globbed ``*<SYMBOL>*.csv``, so symbol
  ``A`` was given ``AMD_1d.csv``.

Both now resolve through ``find_local_bars_csv``, which knows exactly one
path; Auto Lab's Theme run mode reads bars through it (``load_theme_bars``).
All tests use ``tmp_path`` as the repo root and are offline: a Theme run must
never download, and ``yfinance`` is a recording fake.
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
from services.ai.auto_lab_orchestrator.theme_runner import load_theme_bars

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


def _theme_bars(repo_root, symbol):
    """The frame a Theme run would backtest for ``symbol``, or None."""
    bars, missing = load_theme_bars(repo_root / "Live", [symbol.upper()], "1d")
    return None if missing else bars[symbol.upper()]


def test_a_theme_run_does_not_backtest_a_csv_that_merely_mentions_the_symbol(tmp_path):
    # Has a close column and "amd" in its name: the old scorer's +10 match.
    _write(
        tmp_path / "Live" / "data" / "reports" / "amd_peer_comparison.csv",
        "ticker,close\nNVDA,500\nINTC,30\n",
    )

    assert _theme_bars(tmp_path, "AMD") is None


def test_a_theme_run_ignores_real_bars_outside_market_bars(tmp_path):
    for misplaced in (
        tmp_path / "Live" / "data" / "catalog" / "AMD_1d_bars.csv",
        tmp_path / "Live" / "data" / "AMD_1d.csv",
        tmp_path / "data" / "AMD_1d.csv",
    ):
        _write(misplaced)

    assert _theme_bars(tmp_path, "AMD") is None


def test_auto_lab_does_not_give_one_symbol_another_symbols_bars(tmp_path, recording_yfinance):
    _write(output_csv_path(tmp_path, "AMD", "1d"))

    assert find_local_bars_csv(tmp_path, "A", "1d") is None
    with pytest.raises(FileNotFoundError):
        bootstrap_bars_csv(tmp_path, "A", allow_yfinance=False)


def test_a_theme_run_and_auto_lab_resolve_the_same_file(tmp_path):
    canonical = _write(output_csv_path(tmp_path / "Live", "AMD", "1d"))
    # A decoy that would have outscored it under the old ranking (newer, and
    # "bars" + symbol + timeframe in the path), with different closes so the
    # frame says which file was read.
    _write(
        tmp_path / "Live" / "data" / "catalog" / "AMD_1d_bars.csv",
        BARS.replace(",101,", ",901,").replace(",102,", ",902,").replace(",103,", ",903,"),
    )

    frame = _theme_bars(tmp_path, "amd")

    assert frame is not None
    assert list(frame["close"]) == [101, 102, 103]
    assert find_local_bars_csv(tmp_path / "Live", "AMD", "1d") == canonical


def test_an_empty_canonical_file_counts_as_no_bars(tmp_path):
    _write(output_csv_path(tmp_path / "Live", "AMD", "1d"), "date,open,high,low,close,volume\n")

    assert find_local_bars_csv(tmp_path / "Live", "AMD", "1d") is None
    assert _theme_bars(tmp_path, "AMD") is None


def test_a_theme_run_never_downloads_missing_bars(tmp_path, recording_yfinance):
    assert _theme_bars(tmp_path, "AMD") is None
    assert recording_yfinance.calls == []
    assert not (tmp_path / "Live" / "data" / "market_bars").exists()
