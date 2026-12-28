"""A candidate the engine never ran is never a survivor.

bd ReEquity-ygs, ported from the Research Loop onto Auto Lab's Theme run mode
(bd ReEquity-3d0.7). ``relative_strength_rotation`` cannot be written as a
single-symbol script. The Research Loop fell back to a hash proxy for it, and on
real AMD/NVDA/SMH bars that fallback came out ``PASS`` and was counted among the
survivors beside candidates the real engine had tested.

A Theme run has no proxy. A candidate the engine did not run gets an honest
status - ``NOT_BACKTESTABLE`` when the family cannot be expressed,
``UNTESTED`` when the real path did not run for any other reason - carries no
score, is never a survivor, never moves the run status, stays visible in the
report and UI, and teaches memory feedback nothing.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from theme_run_support import cache_bars, temp_live_root, theme_config

from services.ai.auto_lab_orchestrator.adapters import CoreStrategyBacktestAdapter
from services.ai.auto_lab_orchestrator.models import NormalizedBacktestResult
from services.ai.auto_lab_orchestrator.theme_runner import run_theme

ROTATION = "relative_strength_rotation"


def _by_family(result, family):
    matches = [ev for ev in result.evaluations if ev.candidate.family == family]
    assert len(matches) == 1, [ev.candidate.family for ev in result.evaluations]
    return matches[0]


@pytest.fixture
def live_with_bars(tmp_path, bars):
    live = temp_live_root(tmp_path)
    cache_bars(live, "AMD", bars)
    return live


@pytest.fixture
def engine_never_runs(monkeypatch):
    """Every engine call fails, as an unavailable engine would."""

    def failing(self, candidate, bars, goal, symbol):
        return NormalizedBacktestResult(
            candidate_id=candidate.candidate_id,
            symbol=symbol,
            status="error",
            engine="test",
            errors=["engine unavailable in this test"],
        )

    monkeypatch.setattr(CoreStrategyBacktestAdapter, "run_candidate", failing)


def test_inexpressible_family_is_not_backtestable(live_with_bars):
    result = run_theme(theme_config(live_with_bars, ["AMD"]))
    rotation = _by_family(result, ROTATION)

    assert rotation.status == "NOT_BACKTESTABLE"
    assert any("not expressible" in reason for reason in rotation.rejection_reasons)
    # No fabricated numbers at all, not even "for reference".
    assert rotation.score is None
    assert rotation.symbol_results == []
    assert rotation.aggregate_metrics["evaluation_source"] == "not_backtested"


def test_a_not_backtested_candidate_is_never_a_survivor(live_with_bars):
    result = run_theme(theme_config(live_with_bars, ["AMD"]))

    assert ROTATION not in [ev.candidate.family for ev in result.survivors]
    for survivor in result.survivors:
        assert survivor.aggregate_metrics["evaluation_source"] == "real_backtest_engine_adapter"
    # Run status is decided by real survivors only.
    assert result.status == ("PASS" if result.survivors else "WARN")
    assert result.evaluation_basis == "mixed"


def test_run_status_is_not_lifted_without_a_real_pass(live_with_bars):
    config = theme_config(live_with_bars, ["AMD"])
    config.min_trades = 10_000  # no real candidate can clear this

    result = run_theme(config)

    assert result.survivors == []
    assert result.status == "WARN"


def test_any_engine_failure_is_untested(live_with_bars, engine_never_runs):
    """A family that IS expressible but whose engine run failed is UNTESTED."""
    result = run_theme(theme_config(live_with_bars, ["AMD"]))

    momentum = _by_family(result, "momentum_breakout")
    assert momentum.status == "UNTESTED"
    assert momentum.score is None
    assert any("engine did not run" in reason for reason in momentum.rejection_reasons)
    assert _by_family(result, ROTATION).status == "NOT_BACKTESTABLE"
    assert result.survivors == []
    assert result.status == "WARN"
    assert result.evaluation_basis == "none"


def test_unscored_candidates_rank_after_every_scored_one(live_with_bars):
    result = run_theme(theme_config(live_with_bars, ["AMD"]))
    ranked = result.ranked()
    scores = [ev.score for ev in ranked]
    first_unscored = scores.index(None)
    assert all(score is None for score in scores[first_unscored:])


def test_not_backtested_candidate_stays_visible_in_report_and_ui(live_with_bars):
    from ui.auto_lab_ui import theme_candidate_row

    result = run_theme(theme_config(live_with_bars, ["AMD"]))

    payload = json.loads(Path(result.report_paths["json"]).read_text(encoding="utf-8"))
    statuses = {ev["candidate"]["family"]: ev["status"] for ev in payload["evaluations"]}
    assert statuses[ROTATION] == "NOT_BACKTESTABLE"
    assert ROTATION not in [ev["candidate"]["family"] for ev in payload["survivors"]]

    markdown = Path(result.report_paths["markdown"]).read_text(encoding="utf-8")
    assert "NOT_BACKTESTABLE" in markdown
    sections = [
        s for s in markdown.split("\n### ") if "Relative Strength Rotation" in s.split("\n", 1)[0]
    ]
    assert len(sections) == 1
    section = sections[0].split("\n## ", 1)[0]
    assert "Passed the Theme gates" not in section
    assert "Rejected because" not in section
    assert "Per-symbol results" not in section

    row = str(theme_candidate_row(_by_family(result, ROTATION)))
    assert "NOT_BACKTESTABLE" in row
    assert "NOT EVALUATED" in row and "REAL" not in row.replace("NOT EVALUATED", "")


def test_memory_feedback_draws_no_lessons_from_not_backtested_candidates(
    live_with_bars, engine_never_runs
):
    result = run_theme(theme_config(live_with_bars, ["AMD"]))

    feedback = Path(result.feedback_path).read_text(encoding="utf-8")
    lessons = feedback.split("## Lessons for next run", 1)[1].split("## Next", 1)[0]
    assert ROTATION not in lessons
    assert "not expressible" not in lessons
    assert "engine did not run" not in lessons
    assert "Avoid/rework" not in lessons
