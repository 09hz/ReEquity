"""The Research Loop must persist through the typed repository layer.

bd ReEquity-e9s.5 (owner decision 2026-11-28). The typed quant schema had TWO
independent write paths:

  Layer A  services/quant_schema/repository.py typed helpers, reached from
           capture_api -> result_capture, called by the Auto Lab's universe and
           walk-forward runners.
  Layer B  services/research_loop/orchestrator.py's own hand-rolled SQL:
           _insert_compatible() built INSERT statements, guessed placeholder
           styles, quoted identifiers and aliased column names itself.

Two implementations of one concept is AGENTS.md rule 6, and Layer B was the
ONLY writer of backtest_runs and data_quality_events, so neither could simply
be deleted. The owner chose to keep Layer A's typed helpers and port Layer B
onto them.

WHY THE PORT TARGETS repository.py AND NOT capture_api
-------------------------------------------------------
The two layers write different SHAPES, which the bead did not anticipate. One
``capture_research_run`` call produces one experiment_run plus AT MOST one row
per other table, and it writes its own JSON artifact. The Research Loop
produces, for a single loop: one experiment_run, one strategy_run per
candidate, one backtest_run per candidate PER SYMBOL, one walk_forward_run per
candidate, a conditional data_quality_event per candidate, and one universe_run
carrying the ranking.

Routing that through capture_api would either collapse N candidates x M symbols
into a single row set (losing almost all of it) or emit N artifacts and N
experiment_runs for one loop (inventing experiments that never happened).
Porting onto the typed helpers removes the duplicated INSERT logic — which is
the actual rule 6 violation — while preserving the row structure exactly.

WHY DROPPING _insert_compatible IS SAFE
---------------------------------------
Its docstring justified itself as defence against "an older Data Catalog table
named experiment_runs that already exists without the newer typed column".
That defence is now redundant: ``migrate_quant_schema`` calls
``_upgrade_legacy_tables`` (migrations.py:415) for EVERY backend, which
``ALTER TABLE ADD COLUMN``s any missing typed column, and the orchestrator
already migrates before inserting. Verified by reading the call chain, not
assumed.
"""
from __future__ import annotations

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
from services.research_loop.orchestrator import _build_report_markdown, _persist_to_quant_schema


def _candidate(cid: str, symbols: list[str]) -> StrategyCandidate:
    return StrategyCandidate(
        candidate_id=cid,
        strategy_name=f"Strategy {cid}",
        strategy_family="momentum_breakout",
        hypothesis="h",
        symbols=symbols,
        timeframe="1d",
        parameters={"lookback": 20},
    )


def _evaluation(cid: str, symbols: list[str], *, with_warnings: bool) -> CandidateEvaluation:
    return CandidateEvaluation(
        candidate=_candidate(cid, symbols),
        symbol_results=[
            SymbolBacktestResult(
                symbol=symbol,
                total_return=0.12,
                sharpe=0.9,
                max_drawdown=-0.15,
                win_rate=0.55,
                trade_count=11,
                profit_factor=1.3,
                data_quality="PASS",
                warnings=["source:real_backtest_engine_adapter"],
            )
            for symbol in symbols
        ],
        aggregate_metrics={"evaluation_source": "real_backtest_engine_adapter"},
        walk_forward_metrics={
            "window_count": 3,
            "avg_sharpe": 0.7,
            "pass_rate": 0.6,
            "stability_score": 0.5,
        },
        universe_metrics={"pass_rate": 0.6},
        score=61.5,
        status="PASS",
        rejection_reasons=["aggregate_low_sharpe"] if with_warnings else [],
        warnings=["something_notable"] if with_warnings else [],
    )


@pytest.fixture
def loop_result(tmp_path: Path) -> ResearchLoopResult:
    """Two candidates x two symbols, one candidate carrying warnings."""
    config = ResearchLoopConfig(
        symbols=["AMD", "NVDA"],
        max_candidates=2,
        repo_root=str(tmp_path),
        backend="sqlite",
    )
    evaluations = [
        _evaluation("cand_a", ["AMD", "NVDA"], with_warnings=False),
        _evaluation("cand_b", ["AMD", "NVDA"], with_warnings=True),
    ]
    return ResearchLoopResult(
        loop_id="research_loop_test1",
        config=config,
        candidates=[ev.candidate for ev in evaluations],
        evaluations=evaluations,
        survivors=[evaluations[0]],
        report_paths={"json": "reports/loop.json"},
        quant_persist_status="PENDING",
        feedback_path="",
        started_at="2026-11-28T10:00:00+00:00",
        finished_at="2026-11-28T10:05:00+00:00",
        status="PASS",
        errors=[],
    )


@pytest.fixture
def persisted(tmp_path: Path, loop_result: ResearchLoopResult):
    """Run the persist step against a throwaway repo, return the connection."""
    (tmp_path / "Live" / "data" / "catalog").mkdir(parents=True)

    status = _persist_to_quant_schema(tmp_path, loop_result)

    db_path = tmp_path / "Live" / "data" / "catalog" / "data_catalog.sqlite"
    assert db_path.exists(), f"no database was created; status={status}"
    conn = sqlite3.connect(db_path)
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
    """The exact counts the raw-SQL layer produced.

    One experiment for the loop; one strategy_run per candidate; one
    backtest_run per candidate PER SYMBOL; one walk_forward_run per candidate;
    one universe_run for the loop. This is the assertion that a naive port
    through capture_api would fail, because it would collapse 4 backtest rows
    into 1.
    """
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
    # The fixture's candidates were scored by the real engine; bd ReEquity-egs.
    assert row[1] == "research_loop_real_backtest_engine_adapter"
    assert row[2] == "research_loop_filter"


def test_report_discloses_proxy_evaluation_and_limits():
    report = _build_report_markdown({})

    assert "deterministic proxy scoring" in report
    assert "not the real BackTestEngine" in report
    assert "v24.9.3" not in report


def test_report_keeps_its_explanatory_sections():
    """Ported from the retired standalone rich-report self-test.

    These sections are what makes the report readable by someone who did not
    run the loop. They render from an empty payload, so their absence means
    the report structure was dropped, not that the loop produced no results.
    """
    report = _build_report_markdown({})

    for section in (
        "What this loop does",
        "Auto Lab is the experiment worker",
        "## Research gates",
    ):
        assert section in report, f"report lost its {section!r} section"


def test_report_renders_per_candidate_breakdowns():
    """The per-symbol and universe sections are payload-driven.

    They render only inside the candidate loop, so an empty payload cannot
    cover them -- which is why the retired self-test ran the whole
    orchestrator to reach them. One evaluation entry is enough.
    """
    report = _build_report_markdown(
        {
            "loop_id": "test-loop",
            "evaluations": [
                {
                    "candidate": {"strategy_name": "Probe", "candidate_id": "c1"},
                    "status": "pass",
                    "score": 1.0,
                    "aggregate_metrics": {},
                    "walk_forward_metrics": {},
                    "universe_metrics": {"symbols_tested": 2, "pass_symbols": ["AAA"]},
                    "symbol_results": [{"symbol": "AAA"}],
                }
            ],
        }
    )

    assert "#### Per-symbol simulated results" in report
    assert "#### Universe robustness" in report


def test_proxy_adapter_description_does_not_promise_a_patch():
    from services.research_loop.adapters import ProxyBacktestAdapter

    description = ProxyBacktestAdapter().describe()

    assert description["real_backtest_engine"] is False
    assert "deterministic proxy evaluation" in description["next_adapter"]
    assert "v24.9.3" not in description["next_adapter"]


def test_typed_columns_are_populated_not_just_present(persisted):
    """Rows must carry the typed identifiers, not land in legacy aliases.

    The raw-SQL layer wrote whichever columns happened to exist, so a row could
    be "inserted" with almost nothing in it. These are the join keys the Data
    Library needs.
    """
    _, conn = persisted

    experiment_id, artifact_id, module = conn.execute(
        "SELECT experiment_id, artifact_id, module FROM experiment_runs"
    ).fetchone()
    assert experiment_id == "research_loop_test1"
    assert artifact_id == "reports/loop.json"
    assert module == "research_loop"

    rows = conn.execute(
        "SELECT strategy_run_id, experiment_id, symbol, strategy_name FROM strategy_runs"
    ).fetchall()
    assert all(r[1] == "research_loop_test1" for r in rows), "strategy_runs lost its experiment_id"
    assert {r[2] for r in rows} == {"AMD"}, "primary symbol should be the candidate's first"

    bt = conn.execute(
        "SELECT symbol, sharpe, total_return, trade_count, strategy_run_id FROM backtest_runs"
    ).fetchall()
    assert {r[0] for r in bt} == {"AMD", "NVDA"}
    assert all(r[1] == 0.9 for r in bt)
    assert all(r[4] is not None for r in bt), "backtest_runs must link to its strategy_run"


def test_universe_run_carries_the_ranking_and_theme(persisted):
    _, conn = persisted

    universe_name, theme, selected = conn.execute(
        "SELECT universe_name, theme, selected_count FROM universe_runs"
    ).fetchone()
    assert "Research Loop Universe" in universe_name
    assert theme
    assert selected == 1, "one survivor"


# ---------------------------------------------------------------------------
# Rule 6: the old path must be GONE, not merely unused
# ---------------------------------------------------------------------------


def test_insert_compatible_is_deleted():
    """Rule 4: a patch is not done until the old path is deleted."""
    from services.research_loop import orchestrator

    assert not hasattr(orchestrator, "_insert_compatible"), (
        "the hand-rolled INSERT builder still exists; leaving it alongside the "
        "typed helpers is the rule 6 violation this bead closes"
    )


def test_no_raw_inserts_against_quant_tables_outside_the_repository(repo_root):
    """repository.py owns the typed schema's writes.

    A static check, because a second writer is exactly the defect that took an
    audit to find: the bead's own correction note credited producers to deleted
    code and missed this orchestrator entirely.

    TWO rules, because one alone is either vacuous or cries wolf:

    1. Repo-wide, a line naming a QUANT_TABLES table in an INSERT. Catches a
       literal write from anywhere.
    2. Inside the research_loop and quant_schema packages only, ANY
       ``INSERT INTO``. Catches a DYNAMIC builder, which is what actually
       existed: ``_insert_compatible`` wrote
       ``f"INSERT INTO {_quote_ident(table)} ..."`` with the table as a
       variable, so rule 1 alone passed vacuously against the broken code.

    Rule 2 is scoped rather than repo-wide on purpose: market_memory and
    data_catalog legitimately INSERT into their OWN schemas
    (evidence_items, entities, data_artifacts, ...), which this bead is not
    about. Widening rule 2 to the whole repo flagged all of those.
    """
    from services.quant_schema.migrations import QUANT_TABLES

    owner = Path("Live/services/quant_schema/repository.py")
    scoped = (
        Path("Live/services/research_loop"),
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
    """bd ReEquity-e9s.6: the branch was gated on an impossible value.

    result_capture writes data_quality_events only when
    ``category == "data_quality"``, but that string was absent from
    VALID_CATEGORIES, so capture_api raised ValueError before ever reaching it.
    The branch was unreachable by construction, not merely unused.
    """
    from services.quant_schema.capture_api import VALID_CATEGORIES

    assert "data_quality" in VALID_CATEGORIES
