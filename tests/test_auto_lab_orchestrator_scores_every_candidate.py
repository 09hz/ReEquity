"""An Auto Lab experiment produces one result and one scorecard per candidate.

Ported from the hand-run ``auto_lab_orchestrator/self_test.py`` (bd ReEquity-37j.7),
which wrote its report into the real ``Live/data/auto_lab_runs``. Here the
orchestrator's ``live_root`` is ``tmp_path``.
"""

from __future__ import annotations

from pathlib import Path

from services.ai.auto_lab_orchestrator.adapters import ToyBacktestAdapter
from services.ai.auto_lab_orchestrator.models import ExperimentGoal
from services.ai.auto_lab_orchestrator.orchestrator import AutoLabOrchestrator, build_run_id
from services.ai.auto_lab_orchestrator.sample_data import make_sample_bars
from services.ai.auto_lab_orchestrator.templates import starter_strategy_candidates

SYMBOL = "AMD"


def _goal() -> ExperimentGoal:
    return ExperimentGoal(
        question="Find simulation-only candidate strategies for a $12k account.",
        symbols=[SYMBOL],
        timeframe="1d",
        starting_cash=12000.0,
        target_equity=24000.0,
        max_drawdown_pct=30.0,
        min_trades=1,
        max_runs=3,
        simulation_only=True,
    )


def test_run_ids_are_unique_within_the_same_second():
    assert build_run_id() != build_run_id()


def test_every_candidate_gets_a_result_a_scorecard_and_a_report(tmp_path):
    candidates = starter_strategy_candidates(symbol=SYMBOL)[:3]
    orchestrator = AutoLabOrchestrator(adapter=ToyBacktestAdapter(), live_root=tmp_path)

    run = orchestrator.run_experiment(
        goal=_goal(),
        candidates=candidates,
        bars_by_symbol={SYMBOL: make_sample_bars(symbol=SYMBOL, days=180)},
    )

    assert len(run.results) == len(candidates)
    assert len(run.scorecards) == len(candidates)
    report = Path(run.artifacts["report_md"])
    assert report.exists()
    assert tmp_path in report.parents


def test_toy_scorecards_pass_the_engine_but_do_not_hit_a_doubling_target(tmp_path):
    orchestrator = AutoLabOrchestrator(adapter=ToyBacktestAdapter(), live_root=tmp_path)
    run = orchestrator.run_experiment(
        goal=_goal(),
        candidates=starter_strategy_candidates(symbol=SYMBOL)[:3],
        bars_by_symbol={SYMBOL: make_sample_bars(symbol=SYMBOL, days=180)},
    )

    for scorecard in run.scorecards:
        assert scorecard.engine_pass is True
        assert isinstance(scorecard.research_pass, bool)
        assert scorecard.objective_hit is False
        assert scorecard.objective_progress_pct >= 0
