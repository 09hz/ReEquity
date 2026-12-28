"""Persist a Theme run to the typed quant schema so the Experiments tab shows it.

bd ReEquity-3d0.7. Moved from the Research Loop's ``_persist_to_quant_schema``
with its row structure, through ``services/quant_schema/repository.py`` (the
single writer of the typed schema, bd ReEquity-e9s.5):

* one ``experiment_runs`` row for the run;
* one ``strategy_runs`` row per candidate (NOT_BACKTESTABLE / UNTESTED ones
  included, with that status, so the run's full candidate list is visible);
* one ``backtest_runs`` row per candidate PER SYMBOL the engine actually ran;
* one ``walk_forward_runs`` row per backtested candidate, from Auto Lab's
  rolling windows (real engine runs, not the Research Loop's Sharpe-derived
  figure);
* a ``data_quality_events`` row for each candidate with warnings or
  rejection reasons;
* one ``universe_runs`` row carrying the ranking.

WHY NOT capture_api: one ``capture_research_run`` call writes one
experiment_run plus at most one row per other table and its own artifact. It
would collapse N candidates x M symbols into one row set, or invent N
experiments for one run. The typed helpers keep the shape and keep
repository.py the only writer.

Every row id is scoped by ``run_id`` (bd ReEquity-9yl): candidate ids repeat
per theme, and ids built from them alone made the second run of a theme fail
with a UNIQUE constraint and go unstored. Upserting was rejected on purpose -
it would overwrite the earlier run without a trace.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from .theme_models import ThemeRunResult

#: ``experiment_runs.module`` of a Theme run.
THEME_MODULE = "auto_lab_theme"


def run_scoped_id(prefix: str, run_id: str, *parts: str) -> str:
    """A persisted row id unique to ONE Theme run (bd ReEquity-9yl)."""
    return "_".join([prefix, run_id, *parts])


def data_quality_dataset_name(evaluation_source: Any) -> str:
    """``data_quality_events.dataset_name`` for one candidate, from its provenance.

    ``auto_lab_theme_<evaluation_source>``: a real-engine candidate is
    ``auto_lab_theme_real_backtest_engine_adapter``, one the engine never ran is
    ``auto_lab_theme_not_backtested``, and a candidate with no recorded source
    is ``auto_lab_theme_unknown`` rather than being guessed into either
    (bd ReEquity-egs).
    """
    text = str(evaluation_source or "").strip().lower()
    cleaned = "".join(ch if ch.isalnum() else "_" for ch in text).strip("_")
    while "__" in cleaned:
        cleaned = cleaned.replace("__", "_")
    return f"{THEME_MODULE}_{cleaned or 'unknown'}"


def report_artifact_id(repo_root: str | Path, result: ThemeRunResult) -> str | None:
    """The Data Catalog's artifact_id for the run's ``theme_report.json``.

    Every typed row of a Theme run records this, so the Experiments detail
    pane can join the row to the report by artifact_id. It used to record the
    report's FILE PATH (``report_paths["json"]``) - not an id in any registry,
    so the join found nothing by construction (bd ReEquity-3d0.6). The report
    lives outside ``managed_artifacts``, so the catalog's id for it is the
    path-derived one the scanner mints.

    ``None`` when the run wrote no report: no id is better than one that
    points at nothing. The run is still joined through its run_id, which the
    report file declares. A relative report path is read the way the catalog
    stores ``file_path``: relative to the Live root.
    """
    report = str(result.report_paths.get("json") or "").strip()
    if not report:
        return None
    from services.data_catalog.scanner import path_artifact_id

    live_root = (Path(repo_root) / "Live").resolve()
    path = Path(report)
    return path_artifact_id((path if path.is_absolute() else live_root / path).resolve(), live_root)


def persist_theme_run(repo_root: str | Path, result: ThemeRunResult) -> str:
    """Write the run's rows; return ``PASS: ...`` or ``WARN: ...``. Never raises."""
    try:
        from services.database.backend import connect_database
        from services.database.config import load_database_config
        from services.quant_schema.migrations import migrate_quant_schema
        from services.quant_schema.repository import (
            insert_backtest_run,
            insert_data_quality_event,
            insert_experiment_run,
            insert_strategy_run,
            insert_universe_run,
            insert_walk_forward_run,
        )

        db_config = load_database_config(repo_root=str(repo_root))
        artifact_id = report_artifact_id(repo_root, result)
        run_id = result.run_id
        timeframe = result.config.timeframe
        messages: list[str] = []
        inserted = 0

        with connect_database(db_config) as db:
            try:
                migrate_quant_schema(db)
            except Exception as exc:
                messages.append(f"migration warning: {type(exc).__name__}: {exc}")

            insert_experiment_run(
                db,
                experiment_id=run_id,
                module=THEME_MODULE,
                experiment_name=f"Auto Lab Theme: {result.config.theme}",
                status=result.status,
                started_at=result.started_at,
                finished_at=result.finished_at,
                config=result.config.to_dict(),
                artifact_id=artifact_id,
                commit=False,
            )
            inserted += 1

            for evaluation in result.evaluations:
                candidate = evaluation.candidate
                primary_symbol = (
                    candidate.symbols or result.config.normalized_symbols() or ["MULTI"]
                )[0]
                strategy_run_id = run_scoped_id("strat", run_id, candidate.candidate_id)
                evaluation_source = evaluation.aggregate_metrics.get("evaluation_source")

                insert_strategy_run(
                    db,
                    strategy_run_id=strategy_run_id,
                    experiment_id=run_id,
                    artifact_id=artifact_id,
                    strategy_name=candidate.name,
                    strategy_family=candidate.family,
                    symbol=primary_symbol,
                    timeframe=timeframe,
                    parameters=candidate.parameters,
                    status=evaluation.status,
                    created_at=evaluation.evaluated_at,
                    commit=False,
                )
                inserted += 1

                for symbol_result in evaluation.symbol_results:
                    insert_backtest_run(
                        db,
                        backtest_run_id=run_scoped_id(
                            "bt", run_id, candidate.candidate_id, symbol_result.symbol
                        ),
                        strategy_run_id=strategy_run_id,
                        experiment_id=run_id,
                        artifact_id=artifact_id,
                        symbol=symbol_result.symbol,
                        strategy_name=candidate.name,
                        timeframe=timeframe,
                        initial_capital=result.config.initial_cash,
                        total_return=symbol_result.total_return,
                        sharpe=symbol_result.sharpe,
                        max_drawdown=symbol_result.max_drawdown,
                        win_rate=symbol_result.win_rate,
                        profit_factor=symbol_result.profit_factor,
                        trade_count=symbol_result.trade_count,
                        status=evaluation.status,
                        metrics={
                            "profit_factor": symbol_result.profit_factor,
                            "data_quality": symbol_result.data_quality,
                            "warnings": symbol_result.warnings,
                            "buy_hold_max_drawdown": symbol_result.buy_hold_max_drawdown,
                            "drawdown_limit": symbol_result.drawdown_limit,
                            "scorecard_score": symbol_result.score,
                            "scorecard_research_pass": symbol_result.research_pass,
                            "candidate_score": evaluation.score,
                            "simulation_only": True,
                            "evaluation_source": evaluation_source,
                        },
                        created_at=evaluation.evaluated_at,
                        commit=False,
                    )
                    inserted += 1

                walk = evaluation.walk_forward_metrics
                if walk:
                    insert_walk_forward_run(
                        db,
                        walk_forward_run_id=run_scoped_id("wf", run_id, candidate.candidate_id),
                        experiment_id=run_id,
                        artifact_id=artifact_id,
                        symbol=primary_symbol,
                        strategy_name=candidate.name,
                        timeframe=timeframe,
                        window_count=walk.get("window_count"),
                        avg_sharpe=walk.get("avg_sharpe"),
                        max_drawdown=walk.get("max_drawdown"),
                        pass_rate=walk.get("pass_rate"),
                        stability_score=walk.get("stability_score"),
                        status=evaluation.status,
                        metrics={**walk, "simulation_only": True},
                        commit=False,
                    )
                    inserted += 1

                if evaluation.warnings or evaluation.rejection_reasons:
                    insert_data_quality_event(
                        db,
                        event_id=run_scoped_id("dq", run_id, candidate.candidate_id),
                        artifact_id=artifact_id,
                        symbol=",".join(candidate.symbols),
                        dataset_name=data_quality_dataset_name(evaluation_source),
                        severity="warn" if evaluation.status == "PASS" else "info",
                        event_type=f"{THEME_MODULE}_filter",
                        message="; ".join(
                            (evaluation.rejection_reasons or evaluation.warnings)[:5]
                        ),
                        details={
                            "warnings": evaluation.warnings,
                            "rejection_reasons": evaluation.rejection_reasons,
                            "evaluation_source": evaluation_source,
                            "simulation_only": True,
                        },
                        commit=False,
                    )
                    inserted += 1

            insert_universe_run(
                db,
                universe_run_id=f"uni_{run_id}",
                experiment_id=run_id,
                artifact_id=artifact_id,
                universe_name=f"Theme Universe: {result.config.theme}",
                theme=result.config.theme,
                symbols=result.config.normalized_symbols(),
                selected_count=len(result.survivors),
                ranking=[
                    {
                        "name": ev.candidate.name,
                        "family": ev.candidate.family,
                        "score": ev.score,
                        "status": ev.status,
                    }
                    for ev in result.ranked()
                ],
                status=result.status,
                commit=False,
            )
            inserted += 1

            try:
                if hasattr(db, "commit"):
                    db.commit()
                elif hasattr(db, "conn"):
                    db.conn.commit()
            except Exception as exc:
                messages.append(f"commit warning: {type(exc).__name__}: {exc}")

        if inserted:
            return f"PASS: inserted {inserted} typed Theme run rows"
        return "WARN: no quant rows inserted; " + " | ".join(messages[:8])
    except Exception as exc:
        return f"WARN: quant schema persist skipped: {type(exc).__name__}: {exc}"
