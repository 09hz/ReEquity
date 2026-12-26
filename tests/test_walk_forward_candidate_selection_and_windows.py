"""Walk-forward candidate intake, train/test date rules and rolling windows.

Ported from the hand-run Auto Lab walk-forward self-test (bd ReEquity-37j.7).
Every write goes to ``tmp_path``; nothing touches ``Live/data``.
"""

from __future__ import annotations

import json

import pandas as pd
import pytest

from services.ai.auto_lab_orchestrator.models import (
    NormalizedBacktestResult,
    StrategyCandidate,
    StrategyScorecard,
)
from services.ai.auto_lab_orchestrator.walk_forward_runner import (
    WALK_FORWARD_CACHE_CONTRACT,
    build_rolling_windows,
    load_universe_candidate_packet,
    resolve_universe_candidate_packet,
    select_diverse_scorecards,
    summarize_rolling_results,
    validate_walk_forward_dates,
)


@pytest.fixture
def sample_bars() -> pd.DataFrame:
    return pd.DataFrame(
        {
            "date": pd.date_range("2024-01-01", periods=90, freq="D"),
            "open": range(90),
            "high": range(1, 91),
            "low": range(90),
            "close": range(1, 91),
            "volume": [1000] * 90,
        }
    )


def _write_packet(live_root):
    packet_dir = live_root / "data" / "auto_lab_walk_forward_runs" / "_candidate_packet_contract"
    packet_dir.mkdir(parents=True, exist_ok=True)
    packet_path = packet_dir / "universe_results.json"
    packet_path.write_text(
        json.dumps(
            {
                "universe_run_id": "universe_contract",
                "generated_at": "2026-01-01T00:00:00+00:00",
                "symbol_results": [
                    {
                        "symbol": "AMD",
                        "ranked_mutations": [
                            {
                                "candidate_id": "packet_ema",
                                "name": "Packet EMA",
                                "family": "crossover",
                                "script": (
                                    "fast = ema(close, 9)\nslow = ema(close, 21)\n"
                                    "buy when crossover(fast, slow)\nsell when crossunder(fast, slow)"
                                ),
                                "parameters": {"fast": 9, "slow": 21},
                            }
                        ],
                    }
                ],
            }
        ),
        encoding="utf-8",
    )
    return packet_path


def test_universe_candidate_packet_is_loaded_for_the_symbol(tmp_path):
    packet_path = _write_packet(tmp_path)

    candidates, lineage = load_universe_candidate_packet(
        packet_path, symbol="AMD", max_candidates=3
    )

    assert [candidate.candidate_id for candidate in candidates] == ["packet_ema"]
    assert candidates[0].script.startswith("fast = ema")
    assert lineage["universe_run_id"] == "universe_contract"


def test_explicit_candidate_packet_wins_and_walk_forward_dirs_are_not_auto_discovered(tmp_path):
    packet_path = _write_packet(tmp_path)

    assert resolve_universe_candidate_packet(tmp_path, str(packet_path)) == packet_path.resolve()
    assert resolve_universe_candidate_packet(tmp_path) != packet_path.resolve()


def test_walk_forward_cache_contract_identifier():
    assert WALK_FORWARD_CACHE_CONTRACT == "authoritative_universe_packet_v2"


def test_diverse_selection_drops_candidates_with_identical_signals():
    candidates = {
        "ema_a": StrategyCandidate("ema_a", "EMA A", "crossover"),
        "ema_clone": StrategyCandidate("ema_clone", "EMA Clone", "crossover"),
        "rsi_a": StrategyCandidate("rsi_a", "RSI A", "rsi_mean_reversion"),
    }
    scores = [
        StrategyScorecard("ema_a", "AMD", 90.0, "A", engine_pass=True, research_pass=True),
        StrategyScorecard("ema_clone", "AMD", 89.0, "A", engine_pass=True, research_pass=True),
        StrategyScorecard("rsi_a", "AMD", 80.0, "B", engine_pass=True, research_pass=True),
    ]

    def result(candidate_id, index):
        return NormalizedBacktestResult(
            candidate_id,
            "AMD",
            "ok",
            "contract",
            raw_summary={"strategy_result": {"signals": [{"index": index, "side": "BUY"}]}},
        )

    results = [result("ema_a", 1), result("ema_clone", 1), result("rsi_a", 4)]

    diverse = select_diverse_scorecards(
        scorecards=scores, candidates_by_id=candidates, results=results, limit=3
    )

    assert [scorecard.candidate_id for scorecard in diverse] == ["ema_a", "rsi_a"]


def test_valid_train_test_dates_keep_train_before_test():
    valid = validate_walk_forward_dates(
        train_start="2020-01-01",
        train_end="2023-12-31",
        test_start="2024-01-01",
        test_end="2025-12-31",
    )
    assert valid["train_end"] < valid["test_start"]


def test_overlapping_train_test_windows_are_rejected():
    with pytest.raises(ValueError) as excinfo:
        validate_walk_forward_dates(
            train_start="2017-01-01",
            train_end="2023-12-31",
            test_start="2017-01-01",
            test_end="2025-12-31",
        )
    assert "overlap" in str(excinfo.value).lower()


def test_rolling_windows_are_equal_and_non_overlapping(sample_bars):
    windows = build_rolling_windows(sample_bars, window_count=3, min_bars=20)

    assert len(windows) == 3
    assert [window["row_count"] for window in windows] == [30, 30, 30]
    assert windows[0]["end"] < windows[1]["start"] < windows[2]["start"]


def test_rolling_summary_is_robust_when_most_windows_pass():
    robust = summarize_rolling_results(
        [
            {"engine_pass": True, "research_pass": True, "score": 72, "max_drawdown_pct": 8},
            {"engine_pass": True, "research_pass": True, "score": 70, "max_drawdown_pct": 9},
            {"engine_pass": True, "research_pass": False, "score": 60, "max_drawdown_pct": 12},
        ],
        max_drawdown_pct=30,
    )
    assert robust["rolling_status"] == "robust"
    assert round(robust["rolling_pass_rate_pct"], 2) == 66.67


def test_rolling_summary_fails_when_no_window_passes():
    failed = summarize_rolling_results(
        [{"engine_pass": False, "research_pass": False, "score": 0, "max_drawdown_pct": 0}],
        max_drawdown_pct=30,
    )
    assert failed["rolling_status"] == "failed"
