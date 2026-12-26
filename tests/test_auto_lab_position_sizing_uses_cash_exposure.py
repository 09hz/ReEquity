"""Auto Lab simulation sizing turns a cash exposure into a share quantity.

Ported from the hand-run ``sizing_self_test.py`` (bd ReEquity-37j.7). The
script finished by overwriting the git-tracked ``Live/data/market_bars/AMD_1d.csv``
with synthetic bars and spawning ``csv_mutation_retest_sized.py`` against the
real tree. Here the CSV lives under ``tmp_path`` and the sized runner's
``main()`` runs in-process with its live root pointed at ``tmp_path``.
"""

from __future__ import annotations

import pandas as pd
import pytest

from core.BackTestEngine import BackTestEngine
from core.StrategyEngine import StrategySignal
from services.ai.auto_lab_orchestrator import csv_mutation_retest_sized
from services.ai.auto_lab_orchestrator.adapters import normalize_core_backtest_result
from services.ai.auto_lab_orchestrator.bars_bootstrapper import output_csv_path
from services.ai.auto_lab_orchestrator.data_adapters import write_sample_csv
from services.ai.auto_lab_orchestrator.models import ExperimentGoal
from services.ai.auto_lab_orchestrator.scorecard import score_strategy_result
from services.ai.auto_lab_orchestrator.sizing import SizingConfig, compute_simulation_quantity


@pytest.fixture
def rising_bars():
    return pd.DataFrame(
        {
            "time": pd.date_range("2024-01-01", periods=5, freq="D"),
            "open": [100.0, 200.0, 400.0, 500.0, 600.0],
            "high": [101.0, 201.0, 401.0, 501.0, 601.0],
            "low": [99.0, 199.0, 399.0, 499.0, 599.0],
            "close": [100.0, 200.0, 400.0, 500.0, 600.0],
            "volume": [1000] * 5,
        }
    )


@pytest.fixture
def round_trips(rising_bars):
    times = rising_bars["time"]
    return [
        StrategySignal(index=0, time=times[0], side="BUY", price=100.0, rule="buy-1"),
        StrategySignal(index=1, time=times[1], side="SELL", price=200.0, rule="sell-1"),
        StrategySignal(index=2, time=times[2], side="BUY", price=400.0, rule="buy-2"),
        StrategySignal(index=3, time=times[3], side="SELL", price=500.0, rule="sell-2"),
    ]


def test_percent_cash_exposure_overrides_the_candidate_quantity():
    quantity = compute_simulation_quantity(
        initial_cash=12000,
        reference_price=100,
        candidate_parameters={"quantity": 10},
        config=SizingConfig(sizing_mode="percent_cash_exposure", cash_exposure_pct=95),
    )
    assert quantity == 114


def test_the_engine_resizes_each_entry_from_the_current_cash(rising_bars, round_trips):
    result = BackTestEngine().run(
        bars=rising_bars,
        signals=round_trips,
        initial_cash=1000.0,
        quantity=99,
        sizing_mode="percent_cash_exposure",
        cash_exposure_pct=50.0,
        execution_mode="next_open",
        commission_per_order=1.0,
        slippage_bps=0.0,
    )

    assert result.errors == []
    assert [trade.quantity for trade in result.trades] == [2, 1]
    assert result.unfilled_signal_count == 0
    assert result.eligible_buy_signal_count == 2
    assert result.filled_buy_signal_count == 2
    assert result.fill_rate_pct == 100.0


def test_an_unaffordable_fixed_size_fails_the_scorecard_on_fill_rate(rising_bars, round_trips):
    result = BackTestEngine().run(
        bars=rising_bars,
        signals=round_trips,
        initial_cash=1000.0,
        quantity=99,
        sizing_mode="fixed_quantity",
        execution_mode="next_open",
    )
    normalized = normalize_core_backtest_result(
        result, candidate_id="unaffordable-fixed-size", symbol="TEST", engine="core"
    )
    scorecard = score_strategy_result(
        normalized, ExperimentGoal(starting_cash=1000.0, target_equity=1000.0, min_trades=0)
    )

    assert result.fill_rate_pct == 0.0
    assert any("eligible BUY signals were filled" in reason for reason in scorecard.fail_reasons)


def test_the_strict_sized_retest_succeeds_on_csv_bars(tmp_path, monkeypatch):
    live_root = tmp_path / "Live"
    csv_path = write_sample_csv(
        output_csv_path(live_root, symbol="AMD", timeframe="1d"), symbol="AMD", days=260
    )
    monkeypatch.setattr(csv_mutation_retest_sized, "_bootstrap_import_path", lambda: live_root)
    monkeypatch.setattr(
        "sys.argv",
        [
            "csv_mutation_retest_sized.py",
            "--symbol",
            "AMD",
            "--csv-path",
            str(csv_path),
            "--start",
            "2024-01-01",
            "--run-id",
            "__force_csv_baseline__",
            "--sizing-mode",
            "percent_cash_exposure",
            "--cash-exposure-pct",
            "95",
            "--max-total-runs",
            "8",
            "--max-mutations-per-parent",
            "2",
            "--strict",
        ],
    )

    assert csv_mutation_retest_sized.main() == 0
    runs = [p for p in (live_root / "data" / "auto_lab_runs").iterdir() if p.is_dir()]
    assert runs, "the sized retest wrote no run directory under the given live root"
