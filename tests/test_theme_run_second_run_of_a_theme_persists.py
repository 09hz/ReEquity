"""A second Theme run of the same theme persists as a new run.

bd ReEquity-9yl, ported from the Research Loop onto Auto Lab's Theme run mode
(bd ReEquity-3d0.7). Candidate ids are deterministic
(``cand_<theme>_<family>_<n>``), and persisted ids used to be built from the
candidate id alone, so running a theme twice against one catalog hit ``UNIQUE
constraint failed: strategy_runs.strategy_run_id``; the persist step swallowed
it into a WARN and the second run was never stored.

Every per-candidate id is scoped by the run's ``run_id``. Upserting over the
first run was rejected deliberately: it would erase the first run's results.
"""

from __future__ import annotations

import sqlite3

import pytest
from theme_run_support import cache_bars, catalog_path, temp_live_root, theme_config

from services.ai.auto_lab_orchestrator.theme_runner import run_theme
from services.quant_dashboard.queries import load_quant_dashboard

THEME = "AI infrastructure semiconductors"
SYMBOLS = ["AMD", "NVDA"]
CANDIDATES = 5


@pytest.fixture(params=["cached_bars", "no_bars"])
def two_runs(tmp_path, bars, request):
    live = temp_live_root(tmp_path)
    if request.param == "cached_bars":
        for symbol in SYMBOLS:
            cache_bars(live, symbol, bars)

    first = run_theme(theme_config(live, SYMBOLS, theme=THEME, max_candidates=CANDIDATES))
    second = run_theme(theme_config(live, SYMBOLS, theme=THEME, max_candidates=CANDIDATES))

    conn = sqlite3.connect(catalog_path(live))
    try:
        yield live, first, second, conn
    finally:
        conn.close()


def _count(conn, table: str, experiment_id: str) -> int:
    return int(
        conn.execute(
            f"SELECT COUNT(*) FROM {table} WHERE experiment_id = ?", (experiment_id,)
        ).fetchone()[0]
    )


def _expected_backtests(result) -> int:
    return sum(len(ev.symbol_results) for ev in result.evaluations)


def _expected_walk_forward(result) -> int:
    return sum(1 for ev in result.evaluations if ev.walk_forward_metrics)


def test_same_candidate_ids_in_both_runs(two_runs):
    """The precondition of the bug: the generator really does repeat its ids."""
    _, first, second, _ = two_runs
    assert [c.candidate_id for c in first.candidates] == [c.candidate_id for c in second.candidates]
    assert first.run_id != second.run_id


def test_both_runs_report_a_successful_persist(two_runs):
    _, first, second, _ = two_runs
    assert first.quant_persist_status.startswith("PASS"), first.quant_persist_status
    assert second.quant_persist_status.startswith("PASS"), second.quant_persist_status


def test_both_runs_are_stored_in_full(two_runs):
    _, first, second, conn = two_runs
    assert _expected_backtests(first) == _expected_backtests(second)
    for result in (first, second):
        run_id = result.run_id
        assert _count(conn, "experiment_runs", run_id) == 1
        assert _count(conn, "strategy_runs", run_id) == CANDIDATES
        assert _count(conn, "backtest_runs", run_id) == _expected_backtests(result)
        assert _count(conn, "walk_forward_runs", run_id) == _expected_walk_forward(result)
        assert _count(conn, "universe_runs", run_id) == 1


def test_a_run_with_bars_stores_its_backtests(two_runs):
    _, first, _, conn = two_runs
    if first.missing_bars_symbols:
        # A blocked run backtested nothing, so it stores no backtest rows.
        assert _count(conn, "backtest_runs", first.run_id) == 0
    else:
        assert _count(conn, "backtest_runs", first.run_id) > 0
        assert _count(conn, "walk_forward_runs", first.run_id) > 0


def test_second_run_does_not_overwrite_the_first(two_runs):
    _, first, second, conn = two_runs
    first_ids = {
        row[0]
        for row in conn.execute(
            "SELECT strategy_run_id FROM strategy_runs WHERE experiment_id = ?", (first.run_id,)
        )
    }
    second_ids = {
        row[0]
        for row in conn.execute(
            "SELECT strategy_run_id FROM strategy_runs WHERE experiment_id = ?", (second.run_id,)
        )
    }
    assert len(first_ids) == CANDIDATES
    assert first_ids.isdisjoint(second_ids)


def test_backtests_link_to_their_own_runs_strategy_rows(two_runs):
    """backtest_runs.strategy_run_id joins to a strategy_run of the SAME run."""
    _, _, _, conn = two_runs
    orphans = conn.execute(
        """
        SELECT COUNT(*) FROM backtest_runs b
        LEFT JOIN strategy_runs s
          ON s.strategy_run_id = b.strategy_run_id AND s.experiment_id = b.experiment_id
        WHERE s.strategy_run_id IS NULL
        """
    ).fetchone()[0]
    assert orphans == 0


def test_experiments_tab_shows_both_runs(two_runs):
    live, first, second, _ = two_runs
    payload = load_quant_dashboard(repo_root=live.parent, limit=50)

    assert payload.counts["experiment_runs"] == 2
    assert payload.counts["strategy_runs"] == 2 * CANDIDATES
    assert payload.counts["backtest_runs"] == _expected_backtests(first) + _expected_backtests(
        second
    )
