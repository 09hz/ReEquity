"""Cached Auto Lab bars keep reporting the source they were downloaded from.

bd ReEquity-ae4. ``bootstrap_bars_csv`` named the provider (``provider:ibkr``
or ``yfinance``) only on the run that downloaded; every later run reused the
cached CSV and reported ``local_cache:...``, so Yahoo-backed results read as
local data. A sidecar ``<SYMBOL>_<TF>.source.json`` now records the source,
bound to the CSV by content hash. A CSV with no sidecar, or one edited after
the download, keeps reporting ``local_cache:``.

Offline: the provider and ``yfinance`` are fakes; everything is in tmp_path.
"""
from __future__ import annotations

import sys
import types

import pandas as pd
import pytest

from services.ai.auto_lab_orchestrator.bars_bootstrapper import (
    bootstrap_bars_csv,
    output_csv_path,
    provenance_path,
)

START = "2024-01-02"
END = "2024-03-28"


def _bars() -> pd.DataFrame:
    days = pd.bdate_range(START, END)
    n = len(days)
    return pd.DataFrame(
        {
            "time": days,
            "open": [100.0 + i for i in range(n)],
            "high": [102.0 + i for i in range(n)],
            "low": [99.0 + i for i in range(n)],
            "close": [101.0 + i for i in range(n)],
            "volume": [1000 + i for i in range(n)],
        }
    )


class FakeProvider:
    name = "ibkr"

    def __init__(self) -> None:
        self.calls = 0

    def get_history(self, **_kwargs):
        self.calls += 1
        return _bars()


@pytest.fixture
def fake_yfinance(monkeypatch):
    module = types.ModuleType("yfinance")
    module.calls = 0

    def download(**_kwargs):
        module.calls += 1
        frame = _bars().rename(
            columns={"time": "Date", "open": "Open", "high": "High", "low": "Low", "close": "Close", "volume": "Volume"}
        )
        return frame.set_index("Date")

    module.download = download
    monkeypatch.setitem(sys.modules, "yfinance", module)
    return module


def test_reused_yfinance_bars_still_report_yfinance(tmp_path, fake_yfinance):
    first = bootstrap_bars_csv(tmp_path, "TEST", start=START, end=END)
    again = bootstrap_bars_csv(tmp_path, "TEST", start=START, end=END)

    assert first.source == "yfinance"
    assert fake_yfinance.calls == 1, "the second run should have reused the cache"
    assert again.source == "yfinance"


def test_reused_ibkr_bars_still_report_ibkr(tmp_path, fake_yfinance):
    provider = FakeProvider()

    bootstrap_bars_csv(tmp_path, "TEST", start=START, end=END, provider=provider)
    again = bootstrap_bars_csv(tmp_path, "TEST", start=START, end=END, provider=provider)

    assert provider.calls == 1
    assert fake_yfinance.calls == 0
    assert again.source == "provider:ibkr"


def test_bars_without_a_sidecar_report_local(tmp_path, fake_yfinance):
    path = output_csv_path(tmp_path, "TEST", "1d")
    path.parent.mkdir(parents=True)
    _bars().rename(columns={"time": "date"}).to_csv(path, index=False)

    result = bootstrap_bars_csv(tmp_path, "TEST", start=START, end=END)

    assert result.source == f"local_cache:{path}"


def test_bars_edited_after_download_no_longer_claim_the_download_source(tmp_path, fake_yfinance):
    downloaded = bootstrap_bars_csv(tmp_path, "TEST", start=START, end=END)
    path = output_csv_path(tmp_path, "TEST", "1d")
    # Same window, different prices: someone dropped their own file in place.
    edited = _bars()
    edited[["open", "high", "low", "close"]] += 0.5
    edited.rename(columns={"time": "date"}).to_csv(path, index=False)

    again = bootstrap_bars_csv(tmp_path, "TEST", start=START, end=END)

    assert downloaded.source == "yfinance"
    assert again.source == f"local_cache:{path}"


def test_a_new_download_replaces_the_recorded_source(tmp_path, fake_yfinance):
    provider = FakeProvider()
    bootstrap_bars_csv(tmp_path, "TEST", start=START, end=END, prefer_local=False)
    bootstrap_bars_csv(tmp_path, "TEST", start=START, end=END, prefer_local=False, provider=provider)

    again = bootstrap_bars_csv(tmp_path, "TEST", start=START, end=END)

    assert again.source == "provider:ibkr"


def test_the_sidecar_sits_next_to_the_csv_with_no_staging_files_left(tmp_path, fake_yfinance):
    bootstrap_bars_csv(tmp_path, "TEST", start=START, end=END, provider=FakeProvider())

    csv_path = output_csv_path(tmp_path, "TEST", "1d")
    assert provenance_path(csv_path).parent == csv_path.parent
    assert sorted(p.name for p in csv_path.parent.iterdir()) == sorted(
        [csv_path.name, provenance_path(csv_path).name]
    )
