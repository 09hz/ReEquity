"""A Research Loop run writes its reports and shows up on the Quant Dashboard.

Ported from the hand-run ``research_loop/self_test_v24_9_0.py`` (bd ReEquity-37j.7),
which already ran in a temporary repo. It is the only end-to-end check of
``run_research_loop``: generate candidates, score them, write the JSON and
Markdown reports and the market-memory feedback note, persist to the quant
schema, then read the result back through ``load_quant_dashboard``. The other
Research Loop tests cover each stage alone.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from services.quant_dashboard.queries import load_quant_dashboard
from services.research_loop.models import ResearchLoopConfig
from services.research_loop.orchestrator import run_research_loop


@pytest.fixture
def loop_run(tmp_path):
    repo = tmp_path / "repo"
    (repo / "Live" / "data" / "catalog").mkdir(parents=True)
    (repo / "Live" / "app.py").write_text("# temp app\n", encoding="utf-8")
    config = ResearchLoopConfig(
        theme="AI infrastructure semiconductors",
        symbols=["AMD", "NVDA", "SMH"],
        max_candidates=10,
        max_loops=1,
        min_trades=10,
        max_drawdown_vs_buy_hold=0.75,
        min_sharpe=0.25,
        backend="sqlite",
        repo_root=str(repo),
    )
    return repo, run_research_loop(config)


def test_every_candidate_is_generated_and_evaluated(loop_run):
    _, result = loop_run
    # The temp repo caches no bars, so every candidate is proxy-scored and the
    # run is blocked as NO_REAL_BARS rather than reported as a normal PASS/WARN
    # (bd ReEquity-1nh). It is still generated, evaluated, written and persisted.
    assert result.status == "NO_REAL_BARS", result.status
    assert result.missing_bars_symbols == ["AMD", "NVDA", "SMH"]
    assert len(result.candidates) == 10
    assert len(result.evaluations) == 10


def test_reports_and_the_feedback_note_are_written(loop_run):
    _, result = loop_run
    for key in ("json", "markdown"):
        assert result.report_paths.get(key), result.report_paths
        assert Path(result.report_paths[key]).exists()
    assert result.feedback_path
    assert Path(result.feedback_path).exists()


def test_the_run_is_visible_on_the_quant_dashboard(loop_run):
    repo, _ = loop_run
    payload = load_quant_dashboard(repo_root=repo, backend="sqlite", limit=20)

    assert payload.status in {"PASS", "WARN"}, payload
    assert payload.counts["experiment_runs"] >= 1
    assert payload.counts["strategy_runs"] >= 1
    assert payload.counts["backtest_runs"] >= 1
    assert payload.sections["best_backtests"]
