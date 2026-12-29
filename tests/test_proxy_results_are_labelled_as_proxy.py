"""A proxy-scored result must never render like a real backtest.

bd ReEquity-7ti.4. Rows carry ``evaluation_source`` - the real engine's
``real_backtest_engine_adapter``, or ``proxy*`` for numbers a proxy produced -
but only inside ``metrics_json``, and the Experiments tables cap at 10 columns,
so a proxy row and a real row used to look identical.

Auto Lab's Theme run (bd ReEquity-3d0.7) never produces proxy numbers, but
catalogs written by the retired Research Loop still hold proxy rows, so the
Experiments tab must keep telling them apart. These tests persist a real Theme
run into a throwaway SQLite catalog, add a proxy row the way the Research Loop
stored it, read both back with ``load_experiments`` and render the master list
the tab renders. (The per-table sections and their 10-column cap were replaced
by one master list with a fixed Evaluation column in bd ReEquity-3d0.6; the
provenance guarantee is unchanged.)
"""

from __future__ import annotations

from pathlib import Path

import pytest
from dash import html

from services.ai.auto_lab_orchestrator.models import StrategyCandidate
from services.ai.auto_lab_orchestrator.theme_evaluation import not_evaluated
from services.ai.auto_lab_orchestrator.theme_models import (
    ThemeEvaluation,
    ThemeRunConfig,
    ThemeRunResult,
    ThemeSymbolResult,
)
from services.ai.auto_lab_orchestrator.theme_persistence import persist_theme_run
from services.experiments.queries import load_experiments
from services.experiments.ui import render_run_table

REAL = "real_backtest_engine_adapter"
PROXY = "proxy_fallback_after_real_adapter"


def _candidate(cid: str) -> StrategyCandidate:
    return StrategyCandidate(
        candidate_id=cid,
        name=f"Strategy {cid}",
        family="momentum_breakout",
        parameters={"lookback": 20},
        symbols=["AMD"],
    )


def _real_evaluation(cid: str) -> ThemeEvaluation:
    return ThemeEvaluation(
        candidate=_candidate(cid),
        symbol_results=[
            ThemeSymbolResult(
                symbol="AMD",
                total_return=0.12,
                sharpe=0.9,
                max_drawdown=-0.15,
                win_rate=0.55,
                trade_count=11,
                profit_factor=1.3,
                data_quality="PASS",
            )
        ],
        aggregate_metrics={
            "evaluation_source": REAL,
            "avg_total_return": 0.12,
            "worst_drawdown": -0.15,
        },
        walk_forward_metrics={
            "window_count": 3,
            "pass_rate": 0.6,
            "stability_score": 0.5,
            "evaluation_source": REAL,
        },
        universe_metrics={},
        score=61.5,
        status="PASS",
        rejection_reasons=[],
        warnings=[],
    )


def _store_a_research_loop_proxy_row(repo: Path) -> None:
    """A backtest + walk-forward row shaped like the retired Research Loop's.

    Under its experiment_runs row, as the Research Loop wrote them (on the
    owner's catalog its run has its parent row, zero orphans). The parent is
    required since the links became declared foreign keys (bd ReEquity-e9s.2);
    before that this fixture stored children of an experiment that did not
    exist, a shape no real catalog has.
    """
    from services.database.backend import connect_database
    from services.database.config import load_database_config
    from services.quant_schema.repository import (
        insert_backtest_run,
        insert_experiment_run,
        insert_walk_forward_run,
    )

    with connect_database(load_database_config(repo_root=str(repo))) as db:
        insert_experiment_run(
            db,
            experiment_id="research_loop_old",
            module="research_loop",
            experiment_name="Research Loop: proxy era",
            status="PASS",
            commit=False,
        )
        insert_backtest_run(
            db,
            backtest_run_id="bt_research_loop_old_cand_proxy_AMD",
            experiment_id="research_loop_old",
            symbol="AMD",
            strategy_name="Strategy cand_proxy",
            total_return=0.19,
            sharpe=1.4,
            max_drawdown=-0.1,
            trade_count=30,
            status="PASS",
            metrics={"evaluation_source": PROXY, "profit_factor": 2.0, "data_quality": "PASS"},
            commit=False,
        )
        insert_walk_forward_run(
            db,
            walk_forward_run_id="wf_research_loop_old_cand_proxy",
            experiment_id="research_loop_old",
            symbol="AMD",
            strategy_name="Strategy cand_proxy",
            window_count=3,
            avg_sharpe=1.1,
            pass_rate=0.8,
            stability_score=0.7,
            status="PASS",
            metrics={"evaluation_source": "proxy_fallback", "window_count": 3, "avg_sharpe": 1.1},
            commit=False,
        )
        db.commit()


@pytest.fixture
def runs(tmp_path: Path) -> dict:
    """Master-list rows by kind."""
    (tmp_path / "Live" / "data" / "catalog").mkdir(parents=True)
    evaluations = [_real_evaluation("cand_real")]
    result = ThemeRunResult(
        run_id="theme_provenance",
        config=ThemeRunConfig(symbols=["AMD"], live_root=str(tmp_path / "Live")),
        candidates=[ev.candidate for ev in evaluations],
        evaluations=evaluations,
        survivors=evaluations,
        report_paths={},
        quant_persist_status="PENDING",
        feedback_path="",
        started_at="2026-12-26T10:00:00+00:00",
        finished_at="2026-12-26T10:05:00+00:00",
        status="PASS",
    )
    status = persist_theme_run(tmp_path, result)
    assert status.startswith("PASS"), status
    _store_a_research_loop_proxy_row(tmp_path)
    payload = load_experiments(repo_root=tmp_path, limit=50).to_dict()
    by_kind: dict = {}
    for run in payload["runs"]:
        by_kind.setdefault(run["kind"], []).append(run)
    return by_kind


def _walk(component):
    yield component
    children = getattr(component, "children", None)
    if children is None:
        return
    if not isinstance(children, (list, tuple)):
        children = [children]
    for child in children:
        yield from _walk(child)


def _headers(table_card) -> list[str]:
    return [node.children for node in _walk(table_card) if isinstance(node, html.Th)]


def _body_rows(table_card) -> list[html.Tr]:
    tbody = next(node for node in _walk(table_card) if isinstance(node, html.Tbody))
    return list(tbody.children)


def _badge_classes(row: html.Tr) -> list[str]:
    return [
        node.className
        for node in _walk(row)
        if isinstance(node, html.Span) and "experiments-eval-badge" in (node.className or "")
    ]


def _row_for(table_card, id_column: str, needle: str) -> html.Tr:
    headers = _headers(table_card)
    index = headers.index(id_column)
    for row in _body_rows(table_card):
        if needle in str(row.children[index].children):
            return row
    raise AssertionError(f"no row whose {id_column} contains {needle!r}")


@pytest.mark.parametrize("kind", ["backtest", "walk_forward"])
def test_evaluation_source_is_shown_in_the_master_list(runs, kind):
    rows = runs[kind]
    assert rows and all(row.get("evaluation_source") for row in rows), rows
    assert "Evaluation" in _headers(render_run_table(rows))


@pytest.mark.parametrize("kind", ["backtest", "walk_forward"])
def test_proxy_and_real_rows_render_distinguishably(runs, kind):
    card = render_run_table(runs[kind])
    proxy_row = _row_for(card, "Run", "cand_proxy")
    real_row = _row_for(card, "Run", "cand_real")

    assert _badge_classes(proxy_row) == ["experiments-eval-badge experiments-eval-proxy"]
    assert _badge_classes(real_row) == ["experiments-eval-badge experiments-eval-real"]
    assert proxy_row.className == "experiments-row-proxy"
    assert not real_row.className

    proxy_text = [n.children for n in _walk(proxy_row) if isinstance(n, html.Span)]
    assert proxy_text and proxy_text[0].startswith("PROXY")


def test_tables_without_provenance_do_not_grow_an_empty_column(runs):
    headers = _headers(render_run_table(runs["experiment"]))
    assert "Evaluation" not in headers


def test_theme_run_report_badges_a_not_backtested_candidate_apart_from_a_real_one():
    from ui.auto_lab_ui import theme_candidate_row

    real_row = theme_candidate_row(_real_evaluation("cand_real"))
    untested_row = theme_candidate_row(
        not_evaluated(
            _candidate("cand_untested"), status="UNTESTED", reasons=["engine did not run"]
        )
    )

    assert _badge_classes(real_row) == ["experiments-eval-badge experiments-eval-real"]
    assert _badge_classes(untested_row) == ["experiments-eval-badge experiments-eval-other"]
