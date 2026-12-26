"""The Auto Lab mutation retest runs end to end on CSV historical bars.

Ported from the hand-run ``csv_data_self_test.py`` (bd ReEquity-37j.7). The
script wrote a sample CSV into the real ``Live/data/auto_lab_runs`` and spawned
``csv_mutation_retest.py`` as a subprocess against the real tree. Here the CSV
lives under ``tmp_path`` and the runner's ``main()`` runs in-process with its
live root pointed at ``tmp_path``.
"""

from __future__ import annotations

from services.ai.auto_lab_orchestrator import csv_mutation_retest
from services.ai.auto_lab_orchestrator.data_adapters import load_csv_bars, write_sample_csv

SYMBOL = "AMD"


def test_a_sample_csv_loads_as_csv_historical_bars(tmp_path):
    csv_path = write_sample_csv(tmp_path / f"{SYMBOL}.csv", symbol=SYMBOL, days=260)

    bars, profile = load_csv_bars(csv_path=csv_path, symbol=SYMBOL, start="", end="")

    assert len(bars) == profile.row_count
    assert profile.row_count > 100
    assert profile.data_mode == "csv_historical_bars"


def test_the_strict_mutation_retest_succeeds_on_csv_bars(tmp_path, monkeypatch):
    live_root = tmp_path / "Live"
    csv_path = write_sample_csv(tmp_path / "input" / f"{SYMBOL}.csv", symbol=SYMBOL, days=260)
    monkeypatch.setattr(csv_mutation_retest, "_bootstrap_import_path", lambda: live_root)
    monkeypatch.setattr(
        "sys.argv",
        [
            "csv_mutation_retest.py",
            "--symbol",
            SYMBOL,
            "--csv-path",
            str(csv_path),
            "--max-total-runs",
            "12",
            "--max-mutations-per-parent",
            "3",
            "--strict",
        ],
    )

    assert csv_mutation_retest.main() == 0
    runs = [p for p in (live_root / "data" / "auto_lab_runs").iterdir() if p.is_dir()]
    assert runs, "the retest wrote no run directory under the given live root"
