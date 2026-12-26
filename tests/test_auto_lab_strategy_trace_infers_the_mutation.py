"""The strategy build trace explains each mutation relative to its parent.

Ported from the hand-run ``strategy_trace_self_test.py`` (bd ReEquity-37j.7),
which wrote its fixture into the real ``Live/data/auto_lab_runs``. The run
directory here is ``tmp_path``.
"""

from __future__ import annotations

import json
from pathlib import Path

from services.ai.auto_lab_orchestrator.strategy_trace import (
    write_strategy_build_trace_for_report_dir,
)

PARENT_SCRIPT = (
    "r = ta.rsi(close, 14)\nbuy when ta.crossunder(r, 30)\nsell when ta.crossover(r, 70)"
)
CHILD_SCRIPT = "r = ta.rsi(close, 17)\nbuy when ta.crossunder(r, 30)\nsell when ta.crossover(r, 70)"
CHILD_ID = "example_rsi_mean_reversion_rsi_14_to_17"

PAYLOAD = {
    "settings": {
        "sizing_mode": "percent_cash_exposure",
        "cash_exposure_pct": 95,
        "simulation_only": True,
    },
    "parents": [
        {
            "candidate_id": "example_rsi_mean_reversion",
            "name": "RSI Mean Reversion",
            "script": PARENT_SCRIPT,
            "parameters": {"quantity": 114},
            "source": "test",
        }
    ],
    "parent_scorecards": [
        {
            "candidate_id": "example_rsi_mean_reversion",
            "symbol": "AMD",
            "total_score": 77.54,
            "grade": "B",
            "engine_pass": True,
            "research_pass": True,
            "objective_hit": False,
            "objective_progress_pct": 26.39,
            "component_scores": {"return_score": 6.6},
        }
    ],
    "run": {
        "run_id": "strategy_trace_contract",
        "summary": {
            "data_profile": {"symbol": "AMD", "data_mode": "csv_historical_bars", "row_count": 260}
        },
        "candidates": [
            {
                "candidate_id": CHILD_ID,
                "name": "RSI Mean Reversion rsi 14 to 17",
                "script": CHILD_SCRIPT,
                "parameters": {
                    "quantity": 114,
                    "generation": 1,
                    "parent_id": "example_rsi_mean_reversion",
                },
                "source": "mutation_of:example_rsi_mean_reversion",
            }
        ],
        "scorecards": [
            {
                "candidate_id": CHILD_ID,
                "symbol": "AMD",
                "total_score": 86.22,
                "grade": "A",
                "engine_pass": True,
                "research_pass": True,
                "objective_hit": False,
                "objective_progress_pct": 44.88,
                "component_scores": {"return_score": 11.2, "drawdown_score": 20},
                "warnings": ["Target objective not hit."],
                "fail_reasons": [],
            }
        ],
        "results": [
            {
                "candidate_id": CHILD_ID,
                "symbol": "AMD",
                "metrics": {
                    "initial_cash": 12000,
                    "final_equity": 17385.43,
                    "total_return_pct": 44.88,
                    "max_drawdown_pct": 0.0,
                    "trade_count": 4,
                    "win_rate_pct": 100,
                    "profit_factor": 10.0,
                },
            }
        ],
    },
}


def test_an_rsi_length_change_is_traced_as_an_rsi_length_mutation(tmp_path):
    (tmp_path / "mutation_results.json").write_text(json.dumps(PAYLOAD), encoding="utf-8")

    artifacts = write_strategy_build_trace_for_report_dir(tmp_path)

    for path in artifacts.values():
        assert Path(path).exists()
    data = json.loads(Path(artifacts["strategy_build_trace_json"]).read_text(encoding="utf-8"))
    assert data["trace_count"] == 1
    assert data["traces"][0]["mutation"]["type"] == "rsi_length"
