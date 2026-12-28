"""A Theme run persists through the typed repository layer, row for row.

bd ReEquity-e9s.5 made ``services/quant_schema/repository.py`` the single
writer of the typed quant schema; the Research Loop's hand-rolled INSERT
builder (``_insert_compatible``) was deleted then. When the Research Loop was
folded into Auto Lab as the Theme run mode (bd ReEquity-3d0.7) its persist step
moved to ``theme_persistence.persist_theme_run`` with the same row shape:

  one experiment_run per run; one strategy_run per candidate; one backtest_run
  per candidate PER SYMBOL the engine ran; one walk_forward_run per backtested
  candidate; a data_quality_event per candidate with warnings or rejections;
  one universe_run carrying the ranking.

WHY NOT capture_api: one ``capture_research_run`` call writes one
experiment_run plus at most one row per other table and its own artifact, so
it would collapse N candidates x M symbols into one row set (or invent N
experiments). ``test_row_structure_is_preserved`` is the assertion such a port
would fail.
"""

from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest

from services.ai.auto_lab_orchestrator.models import StrategyCandidate
from services.ai.auto_lab_orchestrator.theme_evaluation import not_evaluated
from services.ai.auto_lab_orchestrator.theme_models import (
    ThemeEvaluation,
    ThemeRunConfig,
    ThemeRunResult,
    ThemeSymbolResult,
)
from services.ai.auto_lab_orchestrator.theme_persistence import persist_theme_run
from services.ai.auto_lab_orchestrator.theme_reports import build_theme_report_markdown

RUN_ID = "theme_test1"


def _candidate(
    cid: str, symbols: list[str], family: str = "momentum_breakout"
) -> StrategyCandidate:
    return StrategyCandidate(
        candidate_id=cid,
        name=f"Strategy {cid}",
        family=family,
        parameters={"lookback": 20},
        symbols=symbols,
        notes="h",
    )


def _evaluation(cid: str, symbols: list[str], *, with_warnings: bool) -> ThemeEvaluation:
    return ThemeEvaluation(
        candidate=_candidate(cid, symbols),
        symbol_results=[
            ThemeSymbolResult(
                symbol=symbol,
                total_return=0.12,
                sharpe=0.9,
                max_drawdown=-0.15,
                win_rate=0.55,
                trade_count=11,
                profit_factor=1.3,
                data_quality="PASS",
                warnings=["source:real_backtest_engine_adapter"],
                buy_hold_max_drawdown=-0.4,
                drawdown_limit=-0.3,
                score=70.0,
                research_pass=True,
            )
            for symbol in symbols
        ],
        aggregate_metrics={"evaluation_source": "real_backtest_engine_adapter"},
        walk_forward_metrics={
            "window_count": 3,
            "avg_sharpe": None,
            "pass_rate": 0.6,
            "stability_score": 0.5,
            "evaluation_source": "real_backtest_engine_adapter",
        },
        universe_metrics={"pass_rate": 1.0},
        score=70.0,
        status="PASS",
        rejection_reasons=["aggregate_too_few_trades"] if with_warnings else [],
        warnings=["something_notable"] if with_warnings else [],
    )


def _result(
    tmp_path: Path, evaluations: list[ThemeEvaluation], survivors: int = 1
) -> ThemeRunResult:
    return ThemeRunResult(
        run_id=RUN_ID,
        config=ThemeRunConfig(
            symbols=["AMD", "NVDA"],
            max_candidates=len(evaluations),
            live_root=str(tmp_path / "Live"),
        ),
        candidates=[ev.candidate for ev in evaluations],
        evaluations=evaluations,
        survivors=evaluations[:survivors],
        report_paths={"json": "reports/theme.json"},
        quant_persist_status="PENDING",
        feedback_path="",
        started_at="2026-12-27T10:00:00+00:00",
        finished_at="2026-12-27T10:05:00+00:00",
        status="PASS",
    )


def _persist(tmp_path: Path, result: ThemeRunResult):
    (tmp_path / "Live" / "data" / "catalog").mkdir(parents=True, exist_ok=True)
    status = persist_theme_run(tmp_path, result)
    db_path = tmp_path / "Live" / "data" / "catalog" / "data_catalog.sqlite"
    assert db_path.exists(), f"no database was created; status={status}"
    return status, sqlite3.connect(db_path)


@pytest.fixture
def persisted(tmp_path: Path):
    """Two candidates x two symbols, one candidate carrying warnings."""
    result = _result(
        tmp_path,
        [
            _evaluation("cand_a", ["AMD", "NVDA"], with_warnings=False),
            _evaluation("cand_b", ["AMD", "NVDA"], with_warnings=True),
        ],
    )
    status, conn = _persist(tmp_path, result)
    try:
        yield status, conn
    finally:
        conn.close()


def _count(conn, table: str) -> int:
    return int(conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0])


def test_persist_reports_success(persisted):
    status, _ = persisted
    assert status.startswith("PASS"), status


def test_row_structure_is_preserved(persisted):
    _, conn = persisted

    assert _count(conn, "experiment_runs") == 1
    assert _count(conn, "strategy_runs") == 2
    assert _count(conn, "backtest_runs") == 4, "expected 2 candidates x 2 symbols"
    assert _count(conn, "walk_forward_runs") == 2
    assert _count(conn, "universe_runs") == 1


def test_data_quality_events_stay_conditional(persisted):
    """Only the candidate with warnings/rejections produces an event."""
    _, conn = persisted

    assert _count(conn, "data_quality_events") == 1
    row = conn.execute(
        "SELECT symbol, dataset_name, event_type FROM data_quality_events"
    ).fetchone()
    assert row[1] == "auto_lab_theme_real_backtest_engine_adapter"
    assert row[2] == "auto_lab_theme_filter"


def test_typed_columns_are_populated_not_just_present(persisted, tmp_path):
    """Rows must carry the typed identifiers the Data Library joins on."""
    _, conn = persisted

    experiment_id, artifact_id, module = conn.execute(
        "SELECT experiment_id, artifact_id, module FROM experiment_runs"
    ).fetchone()
    assert experiment_id == RUN_ID
    # Was ``== "reports/theme.json"``: that pinned the defect bd ReEquity-3d0.6
    # fixes. A file path is not an id in any registry, so the Experiments
    # detail pane could never join a Theme run's rows to its report. The row
    # must carry the Data Catalog's id for that file.
    from services.data_catalog.scanner import path_artifact_id

    live_root = (tmp_path / "Live").resolve()
    assert artifact_id == path_artifact_id(live_root / "reports" / "theme.json", live_root)
    assert module == "auto_lab_theme"

    rows = conn.execute(
        "SELECT strategy_run_id, experiment_id, symbol, strategy_name FROM strategy_runs"
    ).fetchall()
    assert all(r[1] == RUN_ID for r in rows), "strategy_runs lost its experiment_id"
    assert {r[2] for r in rows} == {"AMD"}, "primary symbol should be the candidate's first"

    bt = conn.execute(
        "SELECT symbol, sharpe, total_return, trade_count, strategy_run_id FROM backtest_runs"
    ).fetchall()
    assert {r[0] for r in bt} == {"AMD", "NVDA"}
    assert all(r[1] == 0.9 for r in bt)
    assert all(r[4] is not None for r in bt), "backtest_runs must link to its strategy_run"


def test_backtest_rows_record_the_drawdown_reference(persisted):
    import json

    _, conn = persisted
    metrics = [json.loads(row[0]) for row in conn.execute("SELECT metrics_json FROM backtest_runs")]
    assert all(m["buy_hold_max_drawdown"] == -0.4 and m["drawdown_limit"] == -0.3 for m in metrics)


def test_universe_run_carries_the_ranking_and_theme(persisted):
    _, conn = persisted

    universe_name, theme, selected = conn.execute(
        "SELECT universe_name, theme, selected_count FROM universe_runs"
    ).fetchone()
    assert "Theme Universe" in universe_name
    assert theme
    assert selected == 1, "one survivor"


def test_a_not_backtested_candidate_stores_a_strategy_row_and_no_backtest(tmp_path):
    """Its status is visible in Experiments; no numbers are invented for it."""
    rotation = not_evaluated(
        _candidate("cand_rot", ["AMD", "NVDA"], family="relative_strength_rotation"),
        status="NOT_BACKTESTABLE",
        reasons=["family not expressible as a single-symbol script; not backtested"],
    )
    status, conn = _persist(
        tmp_path,
        _result(tmp_path, [_evaluation("cand_a", ["AMD", "NVDA"], with_warnings=False), rotation]),
    )
    try:
        assert status.startswith("PASS"), status
        assert conn.execute(
            "SELECT status FROM strategy_runs WHERE strategy_run_id LIKE '%cand_rot'"
        ).fetchone() == ("NOT_BACKTESTABLE",)
        assert conn.execute(
            "SELECT COUNT(*) FROM backtest_runs WHERE backtest_run_id LIKE '%cand_rot%'"
        ).fetchone() == (0,)
        assert conn.execute(
            "SELECT COUNT(*) FROM walk_forward_runs WHERE walk_forward_run_id LIKE '%cand_rot%'"
        ).fetchone() == (0,)
        assert conn.execute(
            "SELECT dataset_name FROM data_quality_events WHERE event_id LIKE '%cand_rot'"
        ).fetchone() == ("auto_lab_theme_not_backtested",)
    finally:
        conn.close()


# ---------------------------------------------------------------------------
# The report
# ---------------------------------------------------------------------------


def test_report_keeps_its_explanatory_sections():
    """Render from an empty payload: their absence means the structure was dropped."""
    report = build_theme_report_markdown({})

    for section in (
        "What this run does",
        "Auto Lab is the experiment worker",
        "## Research gates",
        "No number in this report comes from a proxy",
    ):
        assert section in report, f"report lost its {section!r} section"


def test_report_renders_per_candidate_breakdowns():
    """The per-symbol, rolling and universe sections are payload-driven."""
    report = build_theme_report_markdown(
        {
            "run_id": "test-run",
            "evaluations": [
                {
                    "candidate": {"name": "Probe", "candidate_id": "c1"},
                    "status": "PASS",
                    "score": 1.0,
                    "aggregate_metrics": {},
                    "walk_forward_metrics": {},
                    "universe_metrics": {"symbols_tested": 2, "pass_symbols": ["AAA"]},
                    "symbol_results": [{"symbol": "AAA"}],
                }
            ],
        }
    )

    assert "#### Per-symbol results" in report
    assert "#### Universe robustness" in report
    assert "#### Rolling windows" in report


# ---------------------------------------------------------------------------
# One writer of the typed schema
# ---------------------------------------------------------------------------


def test_no_raw_inserts_against_quant_tables_outside_the_repository(repo_root):
    """repository.py owns the typed schema's writes.

    Two rules, because one alone is either vacuous or cries wolf:

    1. Repo-wide, a line naming a QUANT_TABLES table in an INSERT.
    2. Inside the Auto Lab and quant_schema packages, ANY ``INSERT INTO``,
       which catches a DYNAMIC builder (the deleted ``_insert_compatible``
       wrote ``f"INSERT INTO {table} ..."``, so rule 1 alone passed vacuously).

    Rule 2 is scoped on purpose: market_memory and data_catalog legitimately
    INSERT into their OWN schemas.
    """
    from services.quant_schema.migrations import QUANT_TABLES

    owner = Path("Live/services/quant_schema/repository.py")
    scoped = (
        Path("Live/services/ai/auto_lab_orchestrator"),
        Path("Live/services/quant_schema"),
    )
    offenders: list[str] = []

    for path in (repo_root / "Live").rglob("*.py"):
        if "__pycache__" in str(path):
            continue
        relative = path.relative_to(repo_root)
        if relative == owner:
            continue

        in_scope = any(parent in relative.parents for parent in scoped)
        text = path.read_text(encoding="utf-8", errors="replace")

        for lineno, line in enumerate(text.splitlines(), 1):
            stripped = line.strip()
            if stripped.startswith("#") or "INSERT INTO" not in stripped.upper():
                continue
            names_a_quant_table = any(table in stripped for table in QUANT_TABLES)
            if names_a_quant_table or in_scope:
                offenders.append(f"{relative}:{lineno}: {stripped[:100]}")

    assert not offenders, (
        "INSERT statements against the typed quant schema exist outside "
        "repository.py (bd ReEquity-e9s.5):\n  " + "\n  ".join(offenders)
    )


def test_data_quality_is_a_valid_capture_category():
    """bd ReEquity-e9s.6: the branch was gated on an impossible value."""
    from services.quant_schema.capture_api import VALID_CATEGORIES

    assert "data_quality" in VALID_CATEGORIES
