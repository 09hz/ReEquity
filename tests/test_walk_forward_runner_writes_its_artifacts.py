"""A full walk-forward CLI run writes its artifacts under the given live root.

Ported from the hand-run Auto Lab walk-forward self-test (bd ReEquity-37j.7),
which spawned ``walk_forward_runner.py`` as a subprocess against the real
``Live/`` tree. Here ``main()`` runs in-process with ``live_root`` pointed at
``tmp_path`` and ``--workers 1`` so no process pool is forked. Capture is
disabled by the env guards in ``tests/conftest.py``.
"""

from __future__ import annotations

import json

from services.ai.auto_lab_orchestrator import walk_forward_runner
from services.ai.auto_lab_orchestrator.bars_bootstrapper import output_csv_path
from services.ai.auto_lab_orchestrator.data_adapters import write_sample_csv

RUN_ID = "walk_forward_contract"

REQUIRED_ARTIFACTS = [
    "walk_forward_universe_results.json",
    "walk_forward_universe_report.md",
    "walk_forward_symbol_leaderboard.md",
    "overfit_warning_report.md",
    "top_walk_forward_strategy_algorithm.md",
    "paper_review_queue.json",
    "paper_review_queue.md",
]


def test_walk_forward_cli_run_writes_its_artifacts(tmp_path, monkeypatch):
    live_root = tmp_path / "Live"
    for symbol in ["AMD", "NVDA"]:
        write_sample_csv(
            output_csv_path(live_root, symbol=symbol, timeframe="1d"), symbol=symbol, days=260
        )
    monkeypatch.setattr(walk_forward_runner, "_bootstrap_import_path", lambda: live_root)
    monkeypatch.setattr(
        "sys.argv",
        [
            "walk_forward_runner.py",
            "--symbols",
            "AMD,NVDA",
            "--run-id",
            RUN_ID,
            "--train-start",
            "2024-01-01",
            "--train-end",
            "2024-05-31",
            "--test-start",
            "2024-06-01",
            "--test-end",
            "2024-09-17",
            "--local-only",
            "--top-n-per-symbol",
            "2",
            "--max-total-runs-per-symbol",
            "6",
            "--max-mutations-per-parent",
            "2",
            "--continue-on-error",
            "--no-cache",
            "--no-universe-packet",
            "--holdout-pct",
            "20",
            "--holdout-min-bars",
            "20",
            "--workers",
            "1",
        ],
    )

    assert walk_forward_runner.main() == 0

    run_dir = live_root / "data" / "auto_lab_walk_forward_runs" / RUN_ID
    missing = [name for name in REQUIRED_ARTIFACTS if not (run_dir / name).exists()]
    assert missing == []

    payload = json.loads(
        (run_dir / "walk_forward_universe_results.json").read_text(encoding="utf-8")
    )
    # Persisted data schema identifier, not a code name.
    assert payload["schema_version"] == "walk_forward_universe_v23_0"
    settings = payload["settings"]
    assert settings["validation_mode"] == "train_unseen_test_then_rolling_stress_then_final_holdout"
    assert settings["rolling_windows"] == 3
    assert settings["holdout_pct"] == 20.0
    assert settings["holdout_min_bars"] == 20
    assert settings["candidate_source"] == "seed_library_fallback"
