"""A data-quality event names the evaluator that actually scored the candidate.

bd ReEquity-egs. The Research Loop used to write every candidate's
``data_quality_events`` row with ``dataset_name='research_loop_proxy'``, so a
candidate scored by the real backtest engine was recorded as proxy output. The
name now comes from the candidate's ``evaluation_source``.

Goes through the real save path (``_persist_to_quant_schema``) into a
throwaway SQLite catalog and reads the rows back.
"""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path

import pytest

from services.research_loop.models import (
    CandidateEvaluation,
    ResearchLoopConfig,
    ResearchLoopResult,
    StrategyCandidate,
    SymbolBacktestResult,
)
from services.research_loop.orchestrator import _persist_to_quant_schema

REAL = "real_backtest_engine_adapter"
PROXY = "proxy_fallback_after_real_adapter"
# Event ids are scoped by the run (bd ReEquity-9yl): dq_<loop_id>_<candidate_id>.
LOOP_ID = "research_loop_dq_source"


def _evaluation(cid: str, source: str | None) -> CandidateEvaluation:
    aggregate: dict[str, float | str] = {"avg_sharpe": 0.4}
    if source is not None:
        aggregate["evaluation_source"] = source
    return CandidateEvaluation(
        candidate=StrategyCandidate(
            candidate_id=cid,
            strategy_name=f"Strategy {cid}",
            strategy_family="momentum_breakout",
            hypothesis="h",
            symbols=["AMD"],
            timeframe="1d",
            parameters={"lookback": 20},
        ),
        symbol_results=[
            SymbolBacktestResult(
                symbol="AMD",
                total_return=0.02,
                sharpe=0.4,
                max_drawdown=-0.2,
                win_rate=0.5,
                trade_count=9,
                profit_factor=1.05,
                data_quality="PASS",
                warnings=[],
            )
        ],
        aggregate_metrics=aggregate,
        walk_forward_metrics={"window_count": 3, "avg_sharpe": 0.3, "pass_rate": 0.3},
        universe_metrics={},
        score=30.0,
        status="REJECT",
        rejection_reasons=["aggregate_low_sharpe"],
        warnings=["something_notable"],
    )


@pytest.fixture
def events(tmp_path: Path) -> dict[str, tuple[str, dict]]:
    (tmp_path / "Live" / "data" / "catalog").mkdir(parents=True)
    evaluations = [
        _evaluation("cand_real", REAL),
        _evaluation("cand_proxy", PROXY),
        _evaluation("cand_unrecorded", None),
    ]
    result = ResearchLoopResult(
        loop_id=LOOP_ID,
        config=ResearchLoopConfig(symbols=["AMD"], repo_root=str(tmp_path)),
        candidates=[ev.candidate for ev in evaluations],
        evaluations=evaluations,
        survivors=[],
        report_paths={},
        quant_persist_status="PENDING",
        feedback_path="",
        started_at="2026-12-26T10:00:00+00:00",
        finished_at="2026-12-26T10:05:00+00:00",
        status="PASS",
        errors=[],
    )
    status = _persist_to_quant_schema(tmp_path, result)
    assert status.startswith("PASS"), status

    conn = sqlite3.connect(tmp_path / "Live" / "data" / "catalog" / "data_catalog.sqlite")
    try:
        rows = conn.execute(
            "SELECT event_id, dataset_name, details_json FROM data_quality_events"
        ).fetchall()
    finally:
        conn.close()
    return {event_id: (name, json.loads(details)) for event_id, name, details in rows}


def test_real_engine_candidate_is_not_recorded_as_proxy(events):
    name, details = events[f"dq_{LOOP_ID}_cand_real"]
    assert name == "research_loop_real_backtest_engine_adapter"
    assert "proxy" not in name
    assert details["evaluation_source"] == REAL


def test_proxy_candidate_is_still_recorded_as_proxy(events):
    name, details = events[f"dq_{LOOP_ID}_cand_proxy"]
    assert name == "research_loop_proxy_fallback_after_real_adapter"
    assert name.startswith("research_loop_proxy")
    assert details["evaluation_source"] == PROXY


def test_candidate_without_provenance_is_not_guessed_into_either_kind(events):
    name, _ = events[f"dq_{LOOP_ID}_cand_unrecorded"]
    assert name == "research_loop_unknown"
