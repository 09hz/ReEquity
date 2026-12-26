"""Universe robustness counts each symbol once, however many mutations it ran.

Ported from the hand-run ``universe_self_test.py`` (bd ReEquity-37j.7). The
script finished by overwriting the git-tracked ``Live/data/market_bars/AMD_1d.csv``
and ``NVDA_1d.csv`` with synthetic bars, then spawned ``universe_runner.py``
against the real tree. Here the CSVs live under ``tmp_path`` and the runner's
``main()`` runs in-process with its live root pointed at ``tmp_path`` and
``--workers 1``, so no process pool is forked.
"""

from __future__ import annotations

from services.ai.auto_lab_orchestrator import universe_runner
from services.ai.auto_lab_orchestrator.bars_bootstrapper import output_csv_path
from services.ai.auto_lab_orchestrator.data_adapters import write_sample_csv
from services.ai.auto_lab_orchestrator.universe_reporter import build_universe_payload


def _mutation(candidate_id, score, research_pass, objective_hit, progress):
    return {
        "candidate_id": candidate_id,
        "strategy_family": "trend",
        "score": score,
        "research_pass": research_pass,
        "objective_hit": objective_hit,
        "objective_progress_pct": progress,
    }


def test_robustness_is_aggregated_per_symbol_not_per_mutation():
    payload = build_universe_payload(
        universe_run_id="aggregation_contract",
        symbols=["AMD", "NVDA"],
        settings={},
        symbol_results=[
            {
                "symbol": "AMD",
                "ranked_mutations": [
                    _mutation("trend_fast", 90.0, True, False, 80.0),
                    _mutation("trend_slow", 70.0, False, True, 100.0),
                ],
            },
            {
                "symbol": "NVDA",
                "ranked_mutations": [_mutation("trend_nvda", 60.0, False, False, 50.0)],
            },
        ],
    )

    robustness = payload["strategy_robustness"][0]
    assert robustness["symbols_tested"] == 2
    assert robustness["symbols"] == ["AMD", "NVDA"]
    assert robustness["symbols_research_pass"] == 1
    assert robustness["symbols_objective_hit"] == 1
    # Each symbol contributes its best family result once: (90 + 60) / 2.
    assert robustness["avg_score"] == 75.0
    assert robustness["avg_objective_progress_pct"] == 75.0


def test_a_local_only_universe_run_writes_its_reports(tmp_path, monkeypatch):
    live_root = tmp_path / "Live"
    for symbol in ("AMD", "NVDA"):
        write_sample_csv(output_csv_path(live_root, symbol=symbol, timeframe="1d"), symbol=symbol)
    monkeypatch.setattr(universe_runner, "_bootstrap_import_path", lambda: live_root)
    monkeypatch.setattr(
        "sys.argv",
        [
            "universe_runner.py",
            "--symbols",
            "AMD,NVDA",
            "--run-id",
            "universe_contract",
            "--start",
            "2024-01-01",
            "--local-only",
            "--max-total-runs-per-symbol",
            "6",
            "--max-mutations-per-parent",
            "2",
            "--continue-on-error",
            "--no-cache",
            "--workers",
            "1",
        ],
    )

    assert universe_runner.main() == 0

    run_dir = live_root / "data" / "auto_lab_universe_runs" / "universe_contract"
    for name in (
        "universe_results.json",
        "universe_report.md",
        "symbol_leaderboard.md",
        "strategy_robustness_report.md",
        "top_universe_strategy_algorithm.md",
    ):
        assert (run_dir / name).exists(), name
