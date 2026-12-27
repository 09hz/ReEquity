"""A second run of the same theme persists as a new run.

bd ReEquity-9yl. Candidate ids are deterministic (``cand_<theme>_<family>_<n>``)
and the persisted ids were built from the candidate id alone
(``strat_<candidate_id>``, ``bt_<candidate_id>_<symbol>``,
``wf_<candidate_id>``, ``dq_<candidate_id>``). Running the loop twice with the
same theme against one catalog hit ``UNIQUE constraint failed:
strategy_runs.strategy_run_id``; the persist step swallowed it into a WARN
status, so the second run was not stored at all and the Quant Dashboard showed
only the first.

Every per-candidate id is now scoped by the run's ``loop_id``. Upserting over
the first run was rejected deliberately: it would erase the first run's
results, which is the silent loss this bead reports.
"""

from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest

from services.quant_dashboard.queries import load_quant_dashboard
from services.research_loop.models import ResearchLoopConfig
from services.research_loop.orchestrator import run_research_loop

THEME = "AI infrastructure semiconductors"
SYMBOLS = ["AMD", "NVDA"]
CANDIDATES = 5


def _config(repo: Path, mode: str) -> ResearchLoopConfig:
    return ResearchLoopConfig(
        theme=THEME,
        symbols=list(SYMBOLS),
        max_candidates=CANDIDATES,
        min_trades=1,
        evaluation_mode=mode,
        repo_root=str(repo),
    )


@pytest.fixture(params=["proxy", "hybrid_safe"])
def two_runs(tmp_path, request):
    repo = tmp_path / "repo"
    (repo / "Live" / "data" / "catalog").mkdir(parents=True)
    (repo / "Live" / "app.py").write_text("# temp app\n", encoding="utf-8")

    first = run_research_loop(_config(repo, request.param))
    second = run_research_loop(_config(repo, request.param))

    conn = sqlite3.connect(repo / "Live" / "data" / "catalog" / "data_catalog.sqlite")
    try:
        yield repo, first, second, conn
    finally:
        conn.close()


def _count(conn, table: str, experiment_id: str) -> int:
    return int(
        conn.execute(
            f"SELECT COUNT(*) FROM {table} WHERE experiment_id = ?", (experiment_id,)
        ).fetchone()[0]
    )


def test_same_candidate_ids_in_both_runs(two_runs):
    """The precondition of the bug: the generator really does repeat its ids."""
    _, first, second, _ = two_runs
    assert [c.candidate_id for c in first.candidates] == [c.candidate_id for c in second.candidates]
    assert first.loop_id != second.loop_id


def test_both_runs_report_a_successful_persist(two_runs):
    _, first, second, _ = two_runs
    assert first.quant_persist_status.startswith("PASS"), first.quant_persist_status
    assert second.quant_persist_status.startswith("PASS"), second.quant_persist_status


def test_both_runs_are_stored_in_full(two_runs):
    _, first, second, conn = two_runs
    for result in (first, second):
        loop_id = result.loop_id
        assert _count(conn, "experiment_runs", loop_id) == 1
        assert _count(conn, "strategy_runs", loop_id) == CANDIDATES
        assert _count(conn, "backtest_runs", loop_id) == CANDIDATES * len(SYMBOLS)
        assert _count(conn, "walk_forward_runs", loop_id) == CANDIDATES
        assert _count(conn, "universe_runs", loop_id) == 1


def test_second_run_does_not_overwrite_the_first(two_runs):
    _, first, second, conn = two_runs
    first_ids = {
        row[0]
        for row in conn.execute(
            "SELECT strategy_run_id FROM strategy_runs WHERE experiment_id = ?",
            (first.loop_id,),
        )
    }
    second_ids = {
        row[0]
        for row in conn.execute(
            "SELECT strategy_run_id FROM strategy_runs WHERE experiment_id = ?",
            (second.loop_id,),
        )
    }
    assert len(first_ids) == CANDIDATES
    assert first_ids.isdisjoint(second_ids)


def test_backtests_link_to_their_own_runs_strategy_rows(two_runs):
    """backtest_runs.strategy_run_id joins to a strategy_run of the SAME run."""
    _, first, second, conn = two_runs
    orphans = conn.execute(
        """
        SELECT COUNT(*) FROM backtest_runs b
        LEFT JOIN strategy_runs s
          ON s.strategy_run_id = b.strategy_run_id AND s.experiment_id = b.experiment_id
        WHERE s.strategy_run_id IS NULL
        """
    ).fetchone()[0]
    assert orphans == 0


def test_quant_dashboard_shows_both_runs(two_runs):
    repo, first, second, _ = two_runs
    payload = load_quant_dashboard(repo_root=repo, limit=50)

    assert payload.counts["experiment_runs"] == 2
    assert payload.counts["strategy_runs"] == 2 * CANDIDATES
    assert payload.counts["backtest_runs"] == 2 * CANDIDATES * len(SYMBOLS)
