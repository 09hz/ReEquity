from __future__ import annotations

import argparse
import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from services.database.config import SQLITE

from .drawdown_gate import DRAWDOWN_LIMIT_FLOOR
from .memory_feedback import write_memory_feedback
from .models import ResearchLoopConfig, ResearchLoopResult, make_id, utc_now_iso
from .evaluation_pipeline import NOT_REAL_EVALUATED_STATUSES, evaluate_candidate_for_loop
from .strategy_candidate_generator import generate_strategy_candidates


def _repo_root(start: str | Path | None = None) -> Path:
    if start:
        return Path(start).resolve()
    p = Path.cwd().resolve()
    for c in [p, *p.parents]:
        if (c / "Live" / "app.py").exists():
            return c
        if c.name.lower() == "live" and (c / "app.py").exists():
            return c.parent
    return p.parent if p.name.lower() == "live" else p


def _slug(text: str) -> str:
    cleaned = "".join(ch.lower() if ch.isalnum() else "_" for ch in text)
    while "__" in cleaned:
        cleaned = cleaned.replace("__", "_")
    return cleaned.strip("_")[:64] or "research_loop"


def _json_safe(value: Any) -> Any:
    if isinstance(value, dict):
        return {str(k): _json_safe(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_json_safe(v) for v in value]
    if isinstance(value, tuple):
        return [_json_safe(v) for v in value]
    if isinstance(value, (str, int, float, bool)) or value is None:
        return value
    return str(value)


def _write_reports(repo: Path, result_payload: dict[str, Any], loop_id: str, theme: str) -> dict[str, str]:
    date_part = datetime.now().astimezone().strftime("%Y-%m-%d")
    out_dir = repo / "Live" / "data" / "research_loop" / "reports" / date_part
    out_dir.mkdir(parents=True, exist_ok=True)

    base = f"{loop_id}_{_slug(theme)}"
    json_path = out_dir / f"{base}.json"
    md_path = out_dir / f"{base}.md"

    json_path.write_text(json.dumps(_json_safe(result_payload), indent=2, sort_keys=True), encoding="utf-8")
    md_path.write_text(_build_report_markdown(result_payload), encoding="utf-8")

    # Best-effort registration with Artifact Writer. This should never break the loop.
    try:
        from services.artifacts.artifact_writer import register_existing_file
        try:
            register_existing_file(path=json_path, repo_root=str(repo), module="research_loop", artifact_type="loop_report")
            register_existing_file(path=md_path, repo_root=str(repo), module="research_loop", artifact_type="loop_report")
        except TypeError:
            register_existing_file(str(json_path))
            register_existing_file(str(md_path))
    except Exception:
        pass

    return {"json": str(json_path), "markdown": str(md_path)}


def _build_report_markdown(payload: dict[str, Any]) -> str:
    lines: list[str] = []
    loop_id = payload.get("loop_id")
    config = payload.get("config", {})
    evaluations = payload.get("evaluations", [])
    survivors = payload.get("survivors", [])

    lines.append(f"# Research Loop Report — {loop_id}")
    lines.append("")
    lines.append("Research/simulation only. No broker calls or live orders.")
    lines.append("")
    missing = list(payload.get("missing_bars_symbols") or [])
    if missing:
        lines.append(f"> **{NO_REAL_BARS_STATUS.replace('_', ' ')} — RESULTS BLOCKED.** {no_real_bars_message(missing)}")
        lines.append("")
    lines.append("## Executive summary")
    lines.append("")
    lines.append(f"- Theme: `{config.get('theme')}`")
    lines.append(f"- Symbols: `{', '.join(config.get('symbols', []))}`")
    lines.append(f"- Backend: `{SQLITE}`")
    lines.append(f"- Mode: `{config.get('mode', 'simulation_only')}`")
    lines.append(f"- Status: `{payload.get('status')}`")
    lines.append(f"- Evaluation basis: `{payload.get('evaluation_basis', 'unknown')}`")
    if missing:
        lines.append(f"- Symbols with no cached bars: `{', '.join(missing)}`")
    lines.append(f"- Quant persist: `{payload.get('quant_persist_status')}`")
    lines.append(f"- Candidates tested: `{len(evaluations)}`")
    lines.append(f"- Survivors: `{len(survivors)}`")
    lines.append("")

    lines.append("## What this loop does")
    lines.append("")
    lines.append("The Research Loop is the research manager. It chooses a theme/symbol set, generates candidates, evaluates them, scores them, stores results, and writes feedback for the next iteration.")
    lines.append("")
    lines.append("Auto Lab is the experiment worker. The target architecture is for this loop to call Auto Lab, BackTestEngine, walk-forward validation, and universe testing as worker tools.")
    lines.append("")
    if payload.get("evaluation_basis") == "real":
        lines.append("Current status: every candidate was backtested by the real StrategyEngine + BackTestEngine on cached bars. Walk-forward and universe figures are still derived from those backtest metrics, not separate out-of-sample runs.")
    else:
        lines.append("Current status: deterministic proxy evaluation is active. This report is useful for testing the orchestration and scoring path, but it is not a real historical backtest.")
    lines.append("")

    lines.append("## Research gates")
    lines.append("")
    lines.append("| Gate | Required value |")
    lines.append("| --- | ---: |")
    lines.append(f"| Minimum trades | `{config.get('min_trades')}` |")
    lines.append(
        f"| Max drawdown vs buy-and-hold (max_drawdown_vs_buy_hold) | "
        f"`>= {config.get('max_drawdown_vs_buy_hold')} x each symbol's own buy-and-hold max DD "
        f"over the same bars; limit never tighter than {DRAWDOWN_LIMIT_FLOOR}` |"
    )
    lines.append(f"| Minimum Sharpe | `{config.get('min_sharpe')}` |")
    lines.append("| Universe pass rate | `>= 0.34` |")
    lines.append("| Walk-forward proxy | `avg_sharpe >= min_sharpe * 0.75` |")
    lines.append("")

    ranked = sorted(evaluations, key=lambda item: item.get("score", 0), reverse=True)
    lines.append("## Candidate rankings")
    lines.append("")
    lines.append("| Rank | Strategy | Family | Status | Score | Avg Sharpe | Return | Drawdown | Trades | Reasons |")
    lines.append("| ---: | --- | --- | --- | ---: | ---: | ---: | ---: | ---: | --- |")
    for idx, item in enumerate(ranked, 1):
        candidate = item.get("candidate", {})
        metrics = item.get("aggregate_metrics", {})
        reasons = ", ".join(item.get("rejection_reasons", []))
        lines.append(
            f"| {idx} | {candidate.get('strategy_name')} | {candidate.get('strategy_family')} | "
            f"{item.get('status')} | {item.get('score')} | {metrics.get('avg_sharpe')} | "
            f"{metrics.get('avg_total_return')} | {metrics.get('worst_drawdown')} | "
            f"{metrics.get('total_trades')} | {reasons} |"
        )
    lines.append("")

    lines.append("## Candidate details")
    lines.append("")
    for idx, item in enumerate(ranked, 1):
        candidate = item.get("candidate", {})
        metrics = item.get("aggregate_metrics", {})
        walk = item.get("walk_forward_metrics", {})
        universe = item.get("universe_metrics", {})
        params = candidate.get("parameters", {})
        symbol_results = item.get("symbol_results", [])

        lines.append(f"### {idx}. {candidate.get('strategy_name')}")
        lines.append("")
        lines.append(f"- Candidate ID: `{candidate.get('candidate_id')}`")
        lines.append(f"- Family: `{candidate.get('strategy_family')}`")
        lines.append(f"- Status: `{item.get('status')}`")
        lines.append(f"- Score: `{item.get('score')}`")
        lines.append(f"- Hypothesis: {candidate.get('hypothesis')}")
        lines.append(f"- Parameters: `{json.dumps(params, sort_keys=True)}`")
        lines.append("")
        lines.append("#### Aggregate metrics")
        lines.append("")
        lines.append(f"- Average total return: `{metrics.get('avg_total_return')}`")
        lines.append(f"- Average Sharpe: `{metrics.get('avg_sharpe')}`")
        lines.append(f"- Worst drawdown: `{metrics.get('worst_drawdown')}`")
        lines.append(f"- Average win rate: `{metrics.get('avg_win_rate')}`")
        lines.append(f"- Average profit factor: `{metrics.get('avg_profit_factor')}`")
        lines.append(f"- Total trades: `{metrics.get('total_trades')}`")
        lines.append("")
        lines.append("#### Walk-forward proxy")
        lines.append("")
        lines.append(f"- Windows: `{walk.get('window_count')}`")
        lines.append(f"- Average Sharpe: `{walk.get('avg_sharpe')}`")
        lines.append(f"- Pass rate: `{walk.get('pass_rate')}`")
        lines.append(f"- Stability score: `{walk.get('stability_score')}`")
        lines.append("")
        lines.append("#### Universe robustness")
        lines.append("")
        lines.append(f"- Symbols tested: `{universe.get('symbols_tested')}`")
        lines.append(f"- Pass rate: `{universe.get('pass_rate')}`")
        lines.append(f"- Passing symbols: `{', '.join(universe.get('pass_symbols', []))}`")
        lines.append("")
        lines.append("#### Per-symbol simulated results")
        lines.append("")
        lines.append(
            "| Symbol | Return | Sharpe | Max DD | B&H max DD | DD limit | Win rate | Trades | "
            "Profit factor | Warnings |"
        )
        lines.append("| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | --- |")
        for row in symbol_results:
            lines.append(
                f"| {row.get('symbol')} | {row.get('total_return')} | {row.get('sharpe')} | "
                f"{row.get('max_drawdown')} | {row.get('buy_hold_max_drawdown')} | "
                f"{row.get('drawdown_limit')} | {row.get('win_rate')} | {row.get('trade_count')} | "
                f"{row.get('profit_factor')} | {', '.join(row.get('warnings', []))} |"
            )
        lines.append("")
        if item.get("status") in NOT_REAL_EVALUATED_STATUSES:
            lines.append(f"Not backtested ({item.get('status')}): `{', '.join(item.get('rejection_reasons', []))}`")
            lines.append("")
        elif item.get("rejection_reasons"):
            lines.append(f"Rejected because: `{', '.join(item.get('rejection_reasons', []))}`")
            lines.append("")
        else:
            lines.append("Passed current proxy gates. Next step: real BackTestEngine validation.")
            lines.append("")

    lines.append("## Next recommended action")
    lines.append("")
    if missing:
        lines.append("1. Cache bars for the missing symbols through Auto Lab (bootstrap_bars_csv).")
        lines.append("2. Rerun the loop; nothing from this run should be promoted or treated as rejected.")
    elif survivors:
        lines.append("1. Run the top survivor candidates through a real BackTestEngine adapter.")
        lines.append("2. Then run walk-forward validation on only the survivors.")
        lines.append("3. Promote only candidates that remain stable out-of-sample.")
    else:
        lines.append("1. No candidates passed all current proxy gates.")
        lines.append("2. Generate a wider candidate set or revise gates.")
        lines.append("3. Prefer strategies with more trades, lower drawdown, and stronger universe pass rate.")
    lines.append("")
    lines.append("## Evaluation approach")
    lines.append("")
    if payload.get("evaluation_basis") == "real":
        lines.append(
            "Every candidate was evaluated by the real BackTestEngine on cached bars. "
            "Walk-forward and universe figures are derived from those metrics; validate "
            "survivors with true out-of-sample walk-forward runs before drawing conclusions."
        )
    else:
        lines.append(
            "This evaluation uses deterministic proxy scoring, not the real "
            "BackTestEngine. Treat the results as screening signals rather than "
            "backtest performance; validate promising candidates with the real "
            "simulator and walk-forward analysis before drawing performance conclusions."
        )
    lines.append("")
    lines.append("## Safety note")
    lines.append("")
    lines.append("This report is research/simulation only. It does not place trades, route orders, or connect to a broker.")
    lines.append("")
    return "\n".join(lines).rstrip() + "\n"


def _data_quality_dataset_name(evaluation_source: Any) -> str:
    """``data_quality_events.dataset_name`` for one candidate, from its provenance.

    The name is ``research_loop_<evaluation_source>``, so proxy kinds
    (``proxy``, ``proxy_fallback_after_real_adapter`` ...) still start with
    ``research_loop_proxy`` while a real-engine candidate is recorded as
    ``research_loop_real_backtest_engine_adapter``. A candidate with no recorded
    source is ``research_loop_unknown`` rather than being guessed into either.
    """
    source = _slug(str(evaluation_source)) if evaluation_source else "unknown"
    return f"research_loop_{source}"


def _db_imports():
    from services.database.backend import connect_database
    from services.database.config import load_database_config
    from services.quant_schema.migrations import migrate_quant_schema
    return load_database_config, connect_database, migrate_quant_schema


# The hand-rolled SQL layer was DELETED on 2026-11-28 (bd ReEquity-e9s.5,
# owner decision): _raw_connection, _placeholder, _quote_ident, _execute,
# _rollback, _table_columns, _adapt_value_for_db and _insert_compatible —
# 138 lines whose only consumer was _persist_to_quant_schema.
#
# They made the Research Loop a SECOND, independent writer of the typed quant
# schema alongside services/quant_schema/repository.py: one concept, two
# implementations, which is AGENTS.md rule 6. Every schema change had to be
# made twice, and because nothing compared the two paths they could diverge in
# silence. An audit was needed to find this at all — the bead tracking the
# schema's producers credited them to code that had already been deleted and
# missed this module entirely.
#
# _insert_compatible also guessed: it introspected the live table's columns,
# aliased names it did not find (run_id->experiment_id, payload_json->metrics,
# ...) and inserted whatever happened to match, so a row could be reported as
# "inserted" while carrying almost none of its join keys. Its stated
# justification — legacy tables lacking the typed columns — is handled properly
# by migrate_quant_schema -> _upgrade_legacy_tables (migrations.py:415), which
# ALTER TABLEs the missing columns in before any insert.
#
# Persistence now goes through the typed helpers. Do not reintroduce SQL here:
# tests/test_research_loop_persistence.py fails on any INSERT statement outside
# repository.py.


def _run_scoped_id(prefix: str, loop_id: str, *parts: str) -> str:
    """A persisted row id unique to ONE run of the loop.

    bd ReEquity-9yl. Candidate ids are deterministic per theme
    (``cand_<theme>_<family>_<n>``), so ids built from the candidate id alone
    collided on the second run of a theme: the insert hit a UNIQUE constraint,
    the persist step reported WARN, and the run was never stored. Scoping by
    ``loop_id`` stores every run. Upserting was rejected on purpose — it would
    overwrite the earlier run's results without a trace.
    """
    return "_".join([prefix, loop_id, *parts])


def _persist_to_quant_schema(repo: Path, result: ResearchLoopResult) -> str:
    """Persist a research loop through the TYPED repository helpers.

    bd ReEquity-e9s.5. This used to build its own INSERT statements via
    ``_insert_compatible``, which made the Research Loop a second, independent
    writer of the typed quant schema alongside
    ``quant_schema/repository.py`` — two implementations of one concept
    (AGENTS.md rule 6). Every schema change had to be made twice and the two
    paths could diverge silently.

    The row STRUCTURE is deliberately unchanged, and
    tests/test_research_loop_persistence.py pins it: one experiment_run for the
    loop, one strategy_run per candidate, one backtest_run per candidate PER
    SYMBOL, one walk_forward_run per candidate, a conditional
    data_quality_event per candidate, and one universe_run carrying the
    ranking. That shape is why this is not routed through ``capture_api``: one
    capture call writes at most one row per table plus its own artifact, so it
    would either collapse N x M rows into one or invent N experiments.

    ``_insert_compatible``'s column-aliasing defence is not reimplemented here.
    It justified itself against legacy tables missing the typed columns, and
    ``migrate_quant_schema`` -> ``_upgrade_legacy_tables``
    now ALTER TABLEs those columns in before any insert below runs.
    """
    try:
        load_database_config, connect_database, migrate_quant_schema = _db_imports()
        from services.quant_schema.repository import (
            insert_backtest_run,
            insert_data_quality_event,
            insert_experiment_run,
            insert_strategy_run,
            insert_universe_run,
            insert_walk_forward_run,
        )

        db_config = load_database_config(repo_root=str(repo))
        artifact_id = result.report_paths.get("json", result.loop_id)

        messages: list[str] = []
        inserted = 0

        with connect_database(db_config) as db:
            try:
                migrate_quant_schema(db)
            except Exception as exc:
                messages.append(f"migration warning: {type(exc).__name__}: {exc}")

            insert_experiment_run(
                db,
                experiment_id=result.loop_id,
                module="research_loop",
                experiment_name=f"Research Loop: {result.config.theme}",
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
                strategy_run_id = _run_scoped_id("strat", result.loop_id, candidate.candidate_id)

                insert_strategy_run(
                    db,
                    strategy_run_id=strategy_run_id,
                    experiment_id=result.loop_id,
                    artifact_id=artifact_id,
                    strategy_name=candidate.strategy_name,
                    strategy_family=candidate.strategy_family,
                    symbol=primary_symbol,
                    timeframe=candidate.timeframe,
                    parameters=candidate.parameters,
                    status=evaluation.status,
                    created_at=evaluation.evaluated_at,
                    commit=False,
                )
                inserted += 1

                for symbol_result in evaluation.symbol_results:
                    insert_backtest_run(
                        db,
                        backtest_run_id=_run_scoped_id(
                            "bt", result.loop_id, candidate.candidate_id, symbol_result.symbol
                        ),
                        strategy_run_id=strategy_run_id,
                        experiment_id=result.loop_id,
                        artifact_id=artifact_id,
                        symbol=symbol_result.symbol,
                        strategy_name=candidate.strategy_name,
                        timeframe=candidate.timeframe,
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
                            "candidate_score": evaluation.score,
                            "simulation_only": True,
                            "evaluation_source": evaluation.aggregate_metrics.get(
                                "evaluation_source"
                            ),
                        },
                        created_at=evaluation.evaluated_at,
                        commit=False,
                    )
                    inserted += 1

                insert_walk_forward_run(
                    db,
                    walk_forward_run_id=_run_scoped_id("wf", result.loop_id, candidate.candidate_id),
                    experiment_id=result.loop_id,
                    artifact_id=artifact_id,
                    symbol=primary_symbol,
                    strategy_name=candidate.strategy_name,
                    timeframe=candidate.timeframe,
                    window_count=evaluation.walk_forward_metrics.get("window_count", 3),
                    avg_sharpe=evaluation.walk_forward_metrics.get("avg_sharpe", 0.0),
                    max_drawdown=evaluation.walk_forward_metrics.get("max_drawdown"),
                    pass_rate=evaluation.walk_forward_metrics.get("pass_rate", 0.0),
                    stability_score=evaluation.walk_forward_metrics.get("stability_score", 0.0),
                    status=evaluation.status,
                    metrics={
                        **evaluation.walk_forward_metrics,
                        "simulation_only": True,
                    },
                    commit=False,
                )
                inserted += 1

                if evaluation.warnings or evaluation.rejection_reasons:
                    evaluation_source = evaluation.aggregate_metrics.get("evaluation_source")
                    insert_data_quality_event(
                        db,
                        event_id=_run_scoped_id("dq", result.loop_id, candidate.candidate_id),
                        artifact_id=artifact_id,
                        symbol=",".join(candidate.symbols),
                        dataset_name=_data_quality_dataset_name(evaluation_source),
                        severity="warn" if evaluation.status == "PASS" else "info",
                        event_type="research_loop_filter",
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
                universe_run_id=f"uni_{result.loop_id}",
                experiment_id=result.loop_id,
                artifact_id=artifact_id,
                universe_name=f"Research Loop Universe: {result.config.theme}",
                theme=result.config.theme,
                symbols=result.config.normalized_symbols(),
                selected_count=len(result.survivors),
                ranking=[
                    {
                        "strategy_name": ev.candidate.strategy_name,
                        "strategy_family": ev.candidate.strategy_family,
                        "score": ev.score,
                        "status": ev.status,
                    }
                    for ev in sorted(
                        result.evaluations, key=lambda item: item.score, reverse=True
                    )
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
            return f"PASS: inserted {inserted} typed research rows"
        return "WARN: no quant rows inserted; " + " | ".join(messages[:8])
    except Exception as exc:
        return f"WARN: quant schema persist skipped: {type(exc).__name__}: {exc}"


#: Run status when any symbol had no cached bars (bd ReEquity-1nh).
NO_REAL_BARS_STATUS = "NO_REAL_BARS"


def no_real_bars_message(missing: list[str]) -> str:
    """The one wording of the no-bars warning, shared by report, feedback and UI."""
    return (
        f"No real bars for {', '.join(missing)}: no cached CSV under "
        f"Live/data/market_bars. Every candidate was scored by the deterministic "
        f"hash proxy instead of being backtested, so its rankings and rejections are "
        f"not evidence about these strategies. Cache the bars through Auto Lab "
        f"(bootstrap_bars_csv) and rerun; the Research Loop never downloads data."
    )


def _missing_bars_symbols(config: ResearchLoopConfig, evaluations: list) -> list[str]:
    found: set[str] = set()
    for evaluation in evaluations:
        found.update(evaluation.aggregate_metrics.get("missing_bars_symbols") or [])
    ordered = [symbol for symbol in config.normalized_symbols() if symbol in found]
    return ordered + sorted(found.difference(ordered))


def _evaluation_basis(evaluations: list) -> str:
    """real / proxy / mixed / none, from each candidate's evaluation_source."""
    kinds = set()
    for evaluation in evaluations:
        source = str(evaluation.aggregate_metrics.get("evaluation_source") or "")
        if source == "real_backtest_engine_adapter":
            kinds.add("real")
        elif source.startswith("proxy"):
            kinds.add("proxy")
        else:
            kinds.add("none")
    if not kinds:
        return "none"
    return kinds.pop() if len(kinds) == 1 else "mixed"


def run_research_loop(config: ResearchLoopConfig) -> ResearchLoopResult:
    started_at = utc_now_iso()
    repo = _repo_root(config.repo_root)
    config.repo_root = str(repo)

    loop_id = make_id("research_loop")
    errors: list[str] = []

    candidates = generate_strategy_candidates(config)
    evaluations = [evaluate_candidate_for_loop(config, candidate) for candidate in candidates]
    survivors = [
        item for item in sorted(evaluations, key=lambda ev: ev.score, reverse=True)
        if item.status == "PASS"
    ]

    status = "PASS" if survivors else "WARN"

    # bd ReEquity-1nh: a run whose real evaluation never happened because bars
    # are missing must not come back as an ordinary PASS/WARN with a list of
    # proxy-scored rejections (or survivors). It is blocked, says which
    # symbols are missing, and promotes nothing.
    missing_bars = _missing_bars_symbols(config, evaluations)
    if missing_bars:
        status = NO_REAL_BARS_STATUS
        survivors = []
        errors.append(no_real_bars_message(missing_bars))

    temp_result = ResearchLoopResult(
        loop_id=loop_id,
        config=config,
        candidates=candidates,
        evaluations=evaluations,
        survivors=survivors,
        report_paths={},
        quant_persist_status="PENDING",
        feedback_path="",
        started_at=started_at,
        finished_at=utc_now_iso(),
        status=status,
        errors=errors,
        evaluation_basis=_evaluation_basis(evaluations),
        missing_bars_symbols=missing_bars,
    )

    report_paths = _write_reports(repo, temp_result.to_dict(), loop_id, config.theme)
    temp_result.report_paths = report_paths
    quant_status = _persist_to_quant_schema(repo, temp_result)
    temp_result.quant_persist_status = quant_status
    feedback_path = write_memory_feedback(temp_result)
    temp_result.feedback_path = feedback_path
    temp_result.finished_at = utc_now_iso()

    report_paths = _write_reports(repo, temp_result.to_dict(), loop_id, config.theme)
    temp_result.report_paths = report_paths

    return temp_result


def _parse_symbols(value: str) -> list[str]:
    return [part.strip().upper() for part in str(value or "").split(",") if part.strip()]


def main() -> int:
    parser = argparse.ArgumentParser(description="Run simulation-only strategy/backtest research loop.")
    parser.add_argument("--repo-root", type=str, default=None)
    parser.add_argument("--theme", type=str, default="AI infrastructure semiconductors")
    parser.add_argument("--symbols", type=str, default="AMD,NVDA,SMH")
    parser.add_argument("--max-candidates", type=int, default=10)
    parser.add_argument("--max-loops", type=int, default=1)
    parser.add_argument("--min-trades", type=int, default=10)
    parser.add_argument(
        "--max-drawdown-vs-buy-hold",
        type=float,
        default=ResearchLoopConfig.max_drawdown_vs_buy_hold,
        help="strategy max drawdown must be no worse than this fraction of each "
        "symbol's own buy-and-hold max drawdown (bd ReEquity-e0i)",
    )
    parser.add_argument("--min-sharpe", type=float, default=0.25)
    parser.add_argument("--timeframe", type=str, default="1d")
    parser.add_argument("--evaluation-mode", choices=["proxy", "hybrid_safe", "real_required"], default="hybrid_safe")
    args = parser.parse_args()

    config = ResearchLoopConfig(
        theme=args.theme,
        symbols=_parse_symbols(args.symbols),
        max_candidates=args.max_candidates,
        max_loops=args.max_loops,
        min_trades=args.min_trades,
        max_drawdown_vs_buy_hold=args.max_drawdown_vs_buy_hold,
        min_sharpe=args.min_sharpe,
        timeframe=args.timeframe,
        evaluation_mode=args.evaluation_mode,
        repo_root=args.repo_root,
    )
    result = run_research_loop(config)

    summary = {
        "status": result.status,
        "evaluation_basis": result.evaluation_basis,
        "missing_bars_symbols": result.missing_bars_symbols,
        "loop_id": result.loop_id,
        "theme": result.config.theme,
        "symbols": result.config.normalized_symbols(),
        "candidates": len(result.candidates),
        "survivors": len(result.survivors),
        "quant_persist_status": result.quant_persist_status,
        "report_paths": result.report_paths,
        "feedback_path": result.feedback_path,
        "top_candidates": [
            {
                "strategy_name": item.candidate.strategy_name,
                "family": item.candidate.strategy_family,
                "score": item.score,
                "status": item.status,
            }
            for item in sorted(result.evaluations, key=lambda ev: ev.score, reverse=True)[:5]
        ],
        "safety": "simulation_only_no_broker_no_orders",
    }
    print(json.dumps(summary, indent=2, sort_keys=True))
    return 0 if result.status in {"PASS", "WARN"} else 1


if __name__ == "__main__":
    raise SystemExit(main())