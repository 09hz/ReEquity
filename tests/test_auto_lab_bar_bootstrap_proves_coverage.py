"""Local bar bootstrapping proves coverage of the requested window.

Ported from the hand-run ``bootstrap_self_test.py`` (bd ReEquity-37j.7). That
script overwrote the git-tracked ``Live/data/market_bars/AMD_1d.csv`` with
synthetic bars. Here the live root is ``tmp_path``.

What is NOT ported, deliberately: the script's last step spawned
``bootstrap_bars_and_run.py``. That runner itself spawns
``csv_mutation_retest_sized.py`` as a subprocess from its own file location, so
it cannot be pointed at a temporary tree. The sized retest is exercised
in-process by ``test_auto_lab_position_sizing_uses_cash_exposure.py``. Provider
ordering and fallback are covered by
``test_auto_lab_bars_fall_back_from_ibkr_to_yfinance.py``.
"""

from __future__ import annotations

from pathlib import Path

import pandas as pd
import pytest

from services.ai.auto_lab_orchestrator.bars_bootstrapper import bootstrap_bars_csv, output_csv_path
from services.ai.auto_lab_orchestrator.data_adapters import write_sample_csv

SYMBOL = "AMD"


@pytest.fixture
def local_bars(tmp_path):
    write_sample_csv(output_csv_path(tmp_path, symbol=SYMBOL, timeframe="1d"), symbol=SYMBOL)
    return tmp_path


def _local(live_root, start="", end=""):
    return bootstrap_bars_csv(
        live_root=live_root,
        symbol=SYMBOL,
        start=start,
        end=end,
        timeframe="1d",
        prefer_local=True,
        allow_yfinance=False,
    )


def test_unrestricted_local_bars_pass_coverage_and_quality_with_provenance(local_bars):
    boot = _local(local_bars)

    assert Path(boot.csv_path).exists()
    assert boot.row_count > 100
    assert boot.coverage_ok is True
    assert boot.data_quality_ok is True
    assert boot.data_hash


def test_a_window_inside_the_local_bars_is_covered(local_bars):
    first = _local(local_bars)
    covered = _local(local_bars, start=first.first_date, end=first.last_date)
    assert covered.coverage_ok is True


def test_a_window_past_the_local_bars_fails_when_no_download_is_allowed(local_bars):
    first = _local(local_bars)
    with pytest.raises(ValueError, match="(?i)coverage"):
        _local(local_bars, start=first.first_date, end="2099-12-31")


def test_a_provider_supplies_missing_bars_and_is_named_as_the_source(tmp_path):
    class FakeProvider:
        name = "fake"

        def get_history(self, symbol, timeframe="1d", start=None, end=None):
            dates = pd.date_range("2024-01-01", periods=10, freq="D")
            return pd.DataFrame(
                {
                    "time": dates,
                    "open": [100.0 + i for i in range(10)],
                    "high": [102.0 + i for i in range(10)],
                    "low": [99.0 + i for i in range(10)],
                    "close": [101.0 + i for i in range(10)],
                    "volume": [1000 + i for i in range(10)],
                }
            )

    boot = bootstrap_bars_csv(
        live_root=tmp_path,
        symbol="FAKETEST",
        start="2024-01-01",
        end="2024-01-10",
        timeframe="1d",
        prefer_local=True,
        allow_yfinance=False,
        provider=FakeProvider(),
    )

    assert boot.source == "provider:fake"
    assert boot.coverage_ok is True
    assert boot.data_quality_ok is True
