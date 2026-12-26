"""An insufficient-cash fill error is an execution warning, not an engine failure.

Ported from the hand-run ``execution_quality_self_test.py`` (bd ReEquity-37j.7),
which wrote its report into the real ``Live/data/auto_lab_runs``. The report
directory here is ``tmp_path``.

``normalize_run_execution_quality`` recovers a candidate whose only engine
error was a skipped BUY for lack of cash. It must still leave the research
gates (here: drawdown) authoritative and refresh the run summary.
"""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import pytest

from services.ai.auto_lab_orchestrator.execution_quality import (
    normalize_run_execution_quality,
    write_execution_quality_report,
)
from services.ai.auto_lab_orchestrator.models import ExperimentGoal

CANDIDATE = "example_rsi_mean_reversion_rsi_14_to_9"
INSUFFICIENT_CASH = "Insufficient cash for BUY at index 176: cost $20,402.36, cash $20,000.00"


def _run():
    return SimpleNamespace(
        goal=ExperimentGoal(
            symbols=["AMD"],
            starting_cash=12000.0,
            target_equity=18000.0,
            max_drawdown_pct=30.0,
            min_trades=3,
        ),
        summary={},
        results=[
            SimpleNamespace(
                candidate_id=CANDIDATE,
                symbol="AMD",
                status="error",
                engine="core_strategy_backtest_adapter",
                metrics={
                    "initial_cash": 12000.0,
                    "final_equity": 20000.0,
                    "total_return_pct": 66.6667,
                    "max_drawdown_pct": 35.0,
                    "trade_count": 10,
                    "win_rate_pct": 100.0,
                    "profit_factor": 10.0,
                },
                trades=[],
                equity_curve=[],
                errors=[INSUFFICIENT_CASH],
                warnings=[],
                raw_summary={},
            )
        ],
        scorecards=[
            SimpleNamespace(
                candidate_id=CANDIDATE,
                symbol="AMD",
                total_score=0.0,
                grade="F",
                passed=False,
                engine_pass=False,
                research_pass=False,
                objective_hit=False,
                objective_progress_pct=0.0,
                component_scores={},
                fail_reasons=[INSUFFICIENT_CASH],
                warnings=[],
                retest_recommendation="Fix engine/script/data errors before retesting.",
            )
        ],
    )


@pytest.fixture
def normalized():
    run = _run()
    summary = normalize_run_execution_quality(run, context="test")
    return run, summary


def test_the_candidate_is_recovered_as_an_engine_pass(normalized):
    run, summary = normalized
    assert summary["normalized_count"] == 1
    assert run.scorecards[0].engine_pass is True
    assert run.results[0].status == "ok"
    assert run.results[0].errors == []
    assert any("insufficient" in w.lower() for w in run.scorecards[0].warnings)


def test_the_drawdown_gate_still_fails_the_research_pass(normalized):
    run, _ = normalized
    scorecard = run.scorecards[0]
    assert scorecard.research_pass is False
    assert scorecard.passed is False
    assert any("drawdown" in reason.lower() for reason in scorecard.fail_reasons)


def test_the_configured_target_equity_decides_the_objective(normalized):
    run, _ = normalized
    assert run.scorecards[0].objective_hit is True


def test_the_run_summary_is_refreshed_from_the_corrected_scorecards(normalized):
    run, _ = normalized
    scorecard = run.scorecards[0]
    assert run.summary["passed_count"] == 0
    assert run.summary["best_candidate_id"] == scorecard.candidate_id
    assert run.summary["best_score"] == scorecard.total_score


def test_the_report_is_written_to_the_given_directory(normalized, tmp_path):
    run, summary = normalized
    artifacts = write_execution_quality_report(run, tmp_path / "report", summary)
    assert artifacts
    for path in artifacts.values():
        assert Path(path).exists()
        assert tmp_path in Path(path).parents
