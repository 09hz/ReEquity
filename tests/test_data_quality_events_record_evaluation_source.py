"""A data-quality event names the evaluator that actually scored the candidate.

bd ReEquity-egs. The Research Loop used to write every candidate's
``data_quality_events`` row with ``dataset_name='research_loop_proxy'``, so a
candidate scored by the real backtest engine was recorded as proxy output. The
name comes from the candidate's ``evaluation_source``; since the fold into
Auto Lab's Theme run mode (bd ReEquity-3d0.7) the prefix is
``auto_lab_theme_`` and the only two sources a Theme run produces are the real
engine and ``not_backtested``.

Goes through the real save path (``persist_theme_run``) into a throwaway
SQLite catalog and reads the rows back.
"""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path

import pytest

from services.ai.auto_lab_orchestrator.models import StrategyCandidate
from services.ai.auto_lab_orchestrator.theme_models import (
    ThemeEvaluation,
    ThemeRunConfig,
    ThemeRunResult,
    ThemeSymbolResult,
)
from services.ai.auto_lab_orchestrator.theme_persistence import persist_theme_run

REAL = "real_backtest_engine_adapter"
NOT_BACKTESTED = "not_backtested"
# Event ids are scoped by the run (bd ReEquity-9yl): dq_<run_id>_<candidate_id>.
RUN_ID = "theme_dq_source"


def _evaluation(cid: str, source: str | None) -> ThemeEvaluation:
    aggregate: dict[str, float | str] = {"avg_total_return": 0.02}
    if source is not None:
        aggregate["evaluation_source"] = source
    return ThemeEvaluation(
        candidate=StrategyCandidate(
            candidate_id=cid,
            name=f"Strategy {cid}",
            family="momentum_breakout",
            parameters={"lookback": 20},
            symbols=["AMD"],
        ),
        symbol_results=[
            ThemeSymbolResult(
                symbol="AMD",
                total_return=0.02,
                sharpe=0.4,
                max_drawdown=-0.2,
                win_rate=0.5,
                trade_count=9,
                profit_factor=1.05,
                data_quality="PASS",
            )
        ]
        if source == REAL
        else [],
        aggregate_metrics=aggregate,
        walk_forward_metrics={},
        universe_metrics={},
        score=30.0 if source == REAL else None,
        status="REJECT" if source == REAL else "UNTESTED",
        rejection_reasons=["weak_universe_robustness"],
        warnings=["something_notable"],
    )


@pytest.fixture
def events(tmp_path: Path) -> dict[str, tuple[str, dict]]:
    (tmp_path / "Live" / "data" / "catalog").mkdir(parents=True)
    evaluations = [
        _evaluation("cand_real", REAL),
        _evaluation("cand_untested", NOT_BACKTESTED),
        _evaluation("cand_unrecorded", None),
    ]
    result = ThemeRunResult(
        run_id=RUN_ID,
        config=ThemeRunConfig(symbols=["AMD"], live_root=str(tmp_path / "Live")),
        candidates=[ev.candidate for ev in evaluations],
        evaluations=evaluations,
        survivors=[],
        report_paths={},
        quant_persist_status="PENDING",
        feedback_path="",
        started_at="2026-12-26T10:00:00+00:00",
        finished_at="2026-12-26T10:05:00+00:00",
        status="WARN",
    )
    status = persist_theme_run(tmp_path, result)
    assert status.startswith("PASS"), status

    conn = sqlite3.connect(tmp_path / "Live" / "data" / "catalog" / "data_catalog.sqlite")
    try:
        rows = conn.execute(
            "SELECT event_id, dataset_name, details_json FROM data_quality_events"
        ).fetchall()
    finally:
        conn.close()
    return {event_id: (name, json.loads(details)) for event_id, name, details in rows}


def test_real_engine_candidate_is_recorded_as_real(events):
    name, details = events[f"dq_{RUN_ID}_cand_real"]
    assert name == "auto_lab_theme_real_backtest_engine_adapter"
    assert "proxy" not in name
    assert details["evaluation_source"] == REAL


def test_a_candidate_the_engine_never_ran_is_recorded_as_not_backtested(events):
    name, details = events[f"dq_{RUN_ID}_cand_untested"]
    assert name == "auto_lab_theme_not_backtested"
    assert "real" not in name
    assert details["evaluation_source"] == NOT_BACKTESTED


def test_candidate_without_provenance_is_not_guessed_into_either_kind(events):
    name, _ = events[f"dq_{RUN_ID}_cand_unrecorded"]
    assert name == "auto_lab_theme_unknown"
