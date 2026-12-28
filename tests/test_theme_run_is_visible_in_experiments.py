"""A Theme run writes its reports and shows up in the Experiments tab.

The end-to-end check of ``run_theme`` (bd ReEquity-3d0.7), ported from the
Research Loop's: generate candidates, backtest them on Auto Lab's real engine
over cached bars in a temporary checkout, write the JSON and Markdown reports
and the memory-feedback note, persist to the quant schema, then read the result
back through ``load_experiments`` - the Experiments tab's own query.

The Research Loop version of this test ran with NO bars and still found
backtest rows in the dashboard: they were proxy rows. A Theme run without bars
stores none (see ``test_a_blocked_run_stores_no_backtests``).
"""

from __future__ import annotations

from pathlib import Path

import pytest
from theme_run_support import cache_bars, temp_live_root, theme_config

from services.ai.auto_lab_orchestrator.theme_runner import run_theme
from services.experiments.queries import load_experiments

SYMBOLS = ["AMD", "NVDA", "SMH"]


@pytest.fixture
def theme_run(tmp_path, bars):
    live = temp_live_root(tmp_path)
    for symbol in SYMBOLS:
        cache_bars(live, symbol, bars)
    config = theme_config(
        live, SYMBOLS, theme="AI infrastructure semiconductors", max_candidates=10, min_trades=1
    )
    return live, run_theme(config)


def test_every_candidate_is_generated_and_evaluated(theme_run):
    _, result = theme_run
    assert result.status in {"PASS", "WARN"}, result.status
    assert result.missing_bars_symbols == []
    assert len(result.candidates) == 10
    assert len(result.evaluations) == 10
    # The two rotation variants cannot be scripted; everything else ran for real.
    assert result.evaluation_basis == "mixed"
    real = [
        ev
        for ev in result.evaluations
        if ev.aggregate_metrics["evaluation_source"] == "real_backtest_engine_adapter"
    ]
    assert real and all(len(ev.symbol_results) == len(SYMBOLS) for ev in real)


def test_reports_and_the_feedback_note_are_written(theme_run):
    live, result = theme_run
    for key in ("json", "markdown"):
        assert result.report_paths.get(key), result.report_paths
        path = Path(result.report_paths[key])
        assert path.exists()
        assert path.parent.parent == live / "data" / "auto_lab_theme_runs"
    assert result.feedback_path
    assert Path(result.feedback_path).exists()


def test_the_run_is_visible_in_experiments(theme_run):
    live, result = theme_run
    payload = load_experiments(repo_root=live.parent, limit=50)

    assert payload.status in {"PASS", "WARN"}, payload
    assert payload.counts["experiment_runs"] == 1
    assert payload.counts["strategy_runs"] == 10
    assert payload.counts["backtest_runs"] == sum(
        len(ev.symbol_results) for ev in result.evaluations
    )
    assert payload.counts["backtest_runs"] > 0
    # The master list replaced the per-table sections (bd ReEquity-3d0.6).
    backtests = [run for run in payload.runs if run["kind"] == "backtest"]
    assert backtests
    assert {run["module"] for run in payload.runs} == {"auto_lab_theme"}
    assert {row.get("evaluation_source") for row in backtests} == {"real_backtest_engine_adapter"}


def test_a_blocked_run_stores_no_backtests(tmp_path):
    live = temp_live_root(tmp_path)
    result = run_theme(theme_config(live, SYMBOLS))

    assert result.status == "NO_REAL_BARS"
    payload = load_experiments(repo_root=live.parent, limit=20)
    assert payload.counts["experiment_runs"] == 1
    assert payload.counts["strategy_runs"] == 5
    assert payload.counts["backtest_runs"] == 0
