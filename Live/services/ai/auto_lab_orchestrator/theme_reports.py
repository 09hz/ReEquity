"""Reports and memory feedback for Auto Lab's Theme run mode (bd ReEquity-3d0.7).

``write_theme_reports`` writes ``theme_report.json`` and ``theme_report.md``
into the run's directory under ``Live/data/auto_lab_theme_runs/``, the same
per-run layout the Universe and Walk-Forward runners use.

``write_theme_feedback`` is the memory-feedback writeback carried over from the
Research Loop: lessons for the next run, under
``Live/data/auto_lab_memory_feedback/``. Lessons are drawn only from candidates
the engine actually backtested; a blocked (NO_REAL_BARS) run teaches nothing,
and NOT_BACKTESTABLE / UNTESTED candidates are listed but never turned into
"avoid this" advice (bd ReEquity-1nh, bd ReEquity-ygs).
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from .drawdown_gate import DRAWDOWN_LIMIT_FLOOR
from .theme_models import (
    MIN_UNIVERSE_PASS_RATE,
    NO_REAL_BARS_STATUS,
    NOT_REAL_EVALUATED_STATUSES,
    ThemeRunResult,
)

THEME_RUNS_DIRNAME = "auto_lab_theme_runs"
MEMORY_FEEDBACK_DIRNAME = "auto_lab_memory_feedback"


def theme_runs_dir(live_root: Path) -> Path:
    return Path(live_root) / "data" / THEME_RUNS_DIRNAME


def no_real_bars_message(missing: list[str]) -> str:
    """The one wording of the no-bars warning, shared by report, feedback and UI."""
    return (
        f"No real bars for {', '.join(missing)}: no usable cached CSV under "
        f"Live/data/market_bars (missing, or failing Auto Lab's coverage/quality "
        f"checks). Nothing was backtested, so this run has no rankings, rejections or "
        f"survivors. Cache the bars (a Universe Auto Lab run fetches them) and rerun; "
        f"a Theme run never downloads data."
    )


def _json_safe(value: Any) -> Any:
    if isinstance(value, dict):
        return {str(k): _json_safe(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_json_safe(v) for v in value]
    if isinstance(value, (str, int, float, bool)) or value is None:
        return value
    return str(value)


def _rank_key(item: dict[str, Any]) -> float:
    score = item.get("score")
    return float(score) if isinstance(score, (int, float)) else float("-inf")


def build_theme_report_markdown(payload: dict[str, Any]) -> str:
    """Markdown report for one Theme run, from ``ThemeRunResult.to_dict()``."""
    lines: list[str] = []
    config = payload.get("config", {})
    evaluations = payload.get("evaluations", [])
    survivors = payload.get("survivors", [])
    missing = list(payload.get("missing_bars_symbols") or [])
    real = payload.get("evaluation_basis") == "real"

    lines.append(f"# Auto Lab Theme Run Report — {payload.get('run_id')}")
    lines.append("")
    lines.append("Research/simulation only. No broker calls or live orders.")
    lines.append("")
    if missing:
        lines.append(
            f"> **{NO_REAL_BARS_STATUS.replace('_', ' ')} — RUN BLOCKED.** {no_real_bars_message(missing)}"
        )
        lines.append("")
    lines.append("## Executive summary")
    lines.append("")
    lines.append(f"- Theme: `{config.get('theme')}`")
    lines.append(f"- Symbols: `{', '.join(config.get('symbols', []))}`")
    lines.append(f"- Mode: `{config.get('mode', 'simulation_only')}`")
    lines.append(f"- Status: `{payload.get('status')}`")
    lines.append(f"- Evaluation basis: `{payload.get('evaluation_basis', 'none')}`")
    if missing:
        lines.append(f"- Symbols with no usable cached bars: `{', '.join(missing)}`")
    lines.append(f"- Quant persist: `{payload.get('quant_persist_status')}`")
    lines.append(f"- Candidates: `{len(evaluations)}`")
    lines.append(f"- Survivors: `{len(survivors)}`")
    lines.append(
        f"- Sizing: `{config.get('sizing_mode')}` at `{config.get('cash_exposure_pct')}%` "
        f"of `{config.get('initial_cash')}` simulated cash"
    )
    lines.append("")

    lines.append("## What this run does")
    lines.append("")
    lines.append(
        "A Theme run is an Auto Lab run mode. It turns a theme into candidates from five "
        "strategy families, writes each as a Strategy Language script, and backtests it "
        "on Auto Lab's real StrategyEngine + BackTestEngine path over the cached bars of "
        "every symbol."
    )
    lines.append("")
    lines.append(
        "Auto Lab is the experiment worker: its sizing, scorecard and rolling-window "
        "validation are used unchanged. The Theme run adds the theme families, the "
        "relative drawdown gate and the memory-feedback note."
    )
    lines.append("")
    lines.append(
        "A candidate the engine could not run is NOT_BACKTESTABLE or UNTESTED and has no "
        "score. No number in this report comes from a proxy."
    )
    lines.append("")

    lines.append("## Research gates")
    lines.append("")
    lines.append("| Gate | Required value |")
    lines.append("| --- | ---: |")
    lines.append(f"| Aggregate trades (min_trades) | `>= {config.get('min_trades')}` |")
    lines.append(
        f"| Max drawdown vs buy-and-hold (max_drawdown_vs_buy_hold) | "
        f"`>= {config.get('max_drawdown_vs_buy_hold')} x each symbol's own buy-and-hold max DD "
        f"over the same bars; limit never tighter than {DRAWDOWN_LIMIT_FLOOR}` |"
    )
    lines.append(
        f"| Symbols passing (scorecard research pass + drawdown gate) | `>= {MIN_UNIVERSE_PASS_RATE}` |"
    )
    lines.append("| Average return | `> 0` |")
    lines.append("| Rolling windows | `reported, not a gate` |")
    lines.append("")

    ranked = sorted(evaluations, key=_rank_key, reverse=True)
    lines.append("## Candidate rankings")
    lines.append("")
    lines.append(
        "| Rank | Strategy | Family | Status | Score | Avg return | Worst DD | Trades | Reasons |"
    )
    lines.append("| ---: | --- | --- | --- | ---: | ---: | ---: | ---: | --- |")
    for idx, item in enumerate(ranked, 1):
        candidate = item.get("candidate", {})
        metrics = item.get("aggregate_metrics", {})
        lines.append(
            f"| {idx} | {candidate.get('name')} | {candidate.get('family')} | "
            f"{item.get('status')} | {item.get('score')} | {metrics.get('avg_total_return')} | "
            f"{metrics.get('worst_drawdown')} | {metrics.get('total_trades')} | "
            f"{', '.join(item.get('rejection_reasons', []))} |"
        )
    lines.append("")

    lines.append("## Candidate details")
    lines.append("")
    for idx, item in enumerate(ranked, 1):
        candidate = item.get("candidate", {})
        metrics = item.get("aggregate_metrics", {})
        walk = item.get("walk_forward_metrics", {})
        universe = item.get("universe_metrics", {})
        lines.append(f"### {idx}. {candidate.get('name')}")
        lines.append("")
        lines.append(f"- Candidate ID: `{candidate.get('candidate_id')}`")
        lines.append(f"- Family: `{candidate.get('family')}`")
        lines.append(f"- Status: `{item.get('status')}`")
        lines.append(f"- Score: `{item.get('score')}`")
        lines.append(f"- Hypothesis: {candidate.get('notes')}")
        lines.append(
            f"- Parameters: `{json.dumps(candidate.get('parameters', {}), sort_keys=True)}`"
        )
        lines.append("")
        if item.get("status") in NOT_REAL_EVALUATED_STATUSES:
            lines.append(
                f"Not backtested ({item.get('status')}): `{', '.join(item.get('rejection_reasons', []))}`"
            )
            lines.append("")
            continue

        lines.append("#### Aggregate metrics")
        lines.append("")
        lines.append(f"- Average total return: `{metrics.get('avg_total_return')}`")
        lines.append(f"- Average Sharpe: `{metrics.get('avg_sharpe')}`")
        lines.append(f"- Worst drawdown: `{metrics.get('worst_drawdown')}`")
        lines.append(f"- Average win rate: `{metrics.get('avg_win_rate')}`")
        lines.append(f"- Average profit factor: `{metrics.get('avg_profit_factor')}`")
        lines.append(f"- Total trades: `{metrics.get('total_trades')}`")
        lines.append("")
        lines.append("#### Rolling windows (Auto Lab, fixed candidate)")
        lines.append("")
        lines.append(f"- Windows: `{walk.get('window_count')}`")
        lines.append(f"- Pass rate: `{walk.get('pass_rate')}`")
        lines.append(f"- Stability (median window score / 100): `{walk.get('stability_score')}`")
        lines.append(
            f"- Status by symbol: `{json.dumps(walk.get('status_by_symbol', {}), sort_keys=True)}`"
        )
        lines.append("")
        lines.append("#### Universe robustness")
        lines.append("")
        lines.append(f"- Symbols tested: `{universe.get('symbols_tested')}`")
        lines.append(f"- Pass rate: `{universe.get('pass_rate')}`")
        lines.append(f"- Passing symbols: `{', '.join(universe.get('pass_symbols', []))}`")
        lines.append("")
        lines.append("#### Per-symbol results")
        lines.append("")
        lines.append(
            "| Symbol | Return | Sharpe | Max DD | B&H max DD | DD limit | Score | Research pass | "
            "Trades | Profit factor | Warnings |"
        )
        lines.append("| --- | ---: | ---: | ---: | ---: | ---: | ---: | --- | ---: | ---: | --- |")
        for row in item.get("symbol_results", []):
            lines.append(
                f"| {row.get('symbol')} | {row.get('total_return')} | {row.get('sharpe')} | "
                f"{row.get('max_drawdown')} | {row.get('buy_hold_max_drawdown')} | "
                f"{row.get('drawdown_limit')} | {row.get('score')} | {row.get('research_pass')} | "
                f"{row.get('trade_count')} | {row.get('profit_factor')} | "
                f"{', '.join(row.get('warnings', []))} |"
            )
        lines.append("")
        if item.get("rejection_reasons"):
            lines.append(f"Rejected because: `{', '.join(item.get('rejection_reasons', []))}`")
        else:
            lines.append("Passed the Theme gates. Next step: Auto Lab Walk-Forward Validation.")
        lines.append("")

    lines.append("## Next recommended action")
    lines.append("")
    if missing:
        lines.append(
            "1. Cache bars for the missing symbols (a Universe Auto Lab run fetches them)."
        )
        lines.append(
            "2. Rerun the Theme run; nothing from this run should be promoted or treated as rejected."
        )
    elif survivors:
        lines.append(
            "1. Take the survivors through Auto Lab Walk-Forward Validation (train/test + holdout)."
        )
        lines.append("2. Promote only candidates that remain stable out-of-sample.")
    else:
        lines.append("1. No candidate passed the Theme gates.")
        lines.append("2. Try a wider candidate set or a different symbol universe.")
    lines.append("")
    if not real and not missing and evaluations:
        lines.append("Some candidates were not backtested; see their status for the reason.")
        lines.append("")
    lines.append("## Safety note")
    lines.append("")
    lines.append(
        "This report is research/simulation only. It does not place trades, route orders, or connect to a broker."
    )
    lines.append("")
    return "\n".join(lines).rstrip() + "\n"


def write_theme_reports(
    live_root: Path, result: ThemeRunResult, *, register: bool = True
) -> dict[str, str]:
    out_dir = theme_runs_dir(live_root) / result.run_id
    out_dir.mkdir(parents=True, exist_ok=True)
    json_path = out_dir / "theme_report.json"
    md_path = out_dir / "theme_report.md"
    payload = result.to_dict()
    json_path.write_text(
        json.dumps(_json_safe(payload), indent=2, sort_keys=True), encoding="utf-8"
    )
    md_path.write_text(build_theme_report_markdown(payload), encoding="utf-8")

    # Best-effort registration with the Artifact Writer, as the Research Loop
    # did, so the Data Library lists the reports. Never breaks the run.
    if not register:
        return {"json": str(json_path), "markdown": str(md_path), "run_dir": str(out_dir)}
    try:
        from services.artifacts.artifact_writer import register_existing_file

        for path in (json_path, md_path):
            register_existing_file(
                path=path,
                repo_root=str(Path(live_root).parent),
                module="auto_lab_theme",
                artifact_type="theme_run_report",
                theme=result.config.theme,
            )
    except Exception:
        pass
    return {"json": str(json_path), "markdown": str(md_path), "run_dir": str(out_dir)}


def build_feedback_markdown(result: ThemeRunResult) -> str:
    lines: list[str] = []
    lines.append(f"# Auto Lab Theme Run Feedback — {result.run_id}")
    lines.append("")
    lines.append("Research/simulation only. No broker calls or live orders.")
    lines.append("")
    lines.append(f"- Theme: `{result.config.theme}`")
    lines.append(f"- Symbols: `{', '.join(result.config.normalized_symbols())}`")
    lines.append(f"- Status: `{result.status}`")
    lines.append(f"- Evaluation basis: `{result.evaluation_basis}`")
    lines.append(f"- Candidates: `{len(result.evaluations)}`")
    lines.append(f"- Survivors: `{len(result.survivors)}`")
    lines.append(f"- Quant persist: `{result.quant_persist_status}`")
    lines.append("")

    ranked = result.ranked()
    lines.append("## Top candidates")
    lines.append("")
    for item in ranked[:5]:
        metrics = item.aggregate_metrics
        lines.append(
            f"- **{item.candidate.name}** `{item.status}` score `{item.score}` "
            f"avg_return `{metrics.get('avg_total_return')}` worst_dd `{metrics.get('worst_drawdown')}` "
            f"trades `{metrics.get('total_trades')}` universe_pass `{item.universe_metrics.get('pass_rate')}`"
        )
        if item.status in NOT_REAL_EVALUATED_STATUSES:
            lines.append(f"  - Not backtested: {', '.join(item.rejection_reasons)}")
        elif item.rejection_reasons:
            lines.append(f"  - Rejection reasons: {', '.join(item.rejection_reasons)}")
        lines.append(f"  - Parameters: `{json.dumps(item.candidate.parameters, sort_keys=True)}`")
    lines.append("")

    lines.append("## Lessons for next run")
    lines.append("")
    if result.missing_bars_symbols:
        lines.append(
            f"- NO REAL BARS for `{', '.join(result.missing_bars_symbols)}`. No lessons drawn: "
            f"nothing was backtested. Cache the bars and rerun."
        )
    elif result.survivors:
        for item in result.survivors[:5]:
            lines.append(
                f"- Strengthen hypothesis: `{item.candidate.family}` passed on "
                f"`{', '.join(item.universe_metrics.get('pass_symbols', []))}` with score `{item.score}`."
            )
    else:
        lines.append(
            "- No survivors. Widen the candidate set or the symbol universe before relaxing any gate."
        )

    # Only candidates the engine actually backtested can teach anything.
    rejected = (
        []
        if result.missing_bars_symbols
        else [
            item
            for item in ranked
            if item.status != "PASS" and item.status not in NOT_REAL_EVALUATED_STATUSES
        ]
    )
    common: dict[str, int] = {}
    for item in rejected:
        for reason in item.rejection_reasons:
            common[reason] = common.get(reason, 0) + 1
    for reason, count in sorted(common.items(), key=lambda kv: kv[1], reverse=True)[:5]:
        lines.append(
            f"- Avoid/rework candidates that trigger `{reason}`; seen `{count}` times this run."
        )
    lines.append("")

    lines.append("## Next recommended action")
    lines.append("")
    if result.missing_bars_symbols:
        lines.append("- Cache bars for the missing symbols, then rerun the Theme run.")
    elif result.survivors:
        lines.append("- Run the survivors through Auto Lab Walk-Forward Validation.")
    else:
        lines.append(
            "- Generate a wider candidate set or adjust the theme/symbol universe, then rerun."
        )
    lines.append("")
    lines.append("## Guardrail")
    lines.append("")
    lines.append("- Backtest results are research evidence, not trade signals.")
    return "\n".join(lines).rstrip() + "\n"


def write_theme_feedback(live_root: Path, result: ThemeRunResult) -> str:
    out_dir = Path(live_root) / "data" / MEMORY_FEEDBACK_DIRNAME
    out_dir.mkdir(parents=True, exist_ok=True)
    md_path = out_dir / f"{result.run_id}_feedback.md"
    json_path = out_dir / f"{result.run_id}_feedback.json"
    md_path.write_text(build_feedback_markdown(result), encoding="utf-8")
    json_path.write_text(
        json.dumps(
            _json_safe(
                {
                    "run_id": result.run_id,
                    "theme": result.config.theme,
                    "symbols": result.config.normalized_symbols(),
                    "survivor_count": len(result.survivors),
                    "status": result.status,
                    "evaluation_basis": result.evaluation_basis,
                    "missing_bars_symbols": list(result.missing_bars_symbols),
                    "quant_persist_status": result.quant_persist_status,
                    "top_scores": [
                        {
                            "name": item.candidate.name,
                            "family": item.candidate.family,
                            "score": item.score,
                            "status": item.status,
                            "avg_total_return": item.aggregate_metrics.get("avg_total_return"),
                            "worst_drawdown": item.aggregate_metrics.get("worst_drawdown"),
                            "universe_pass_rate": item.universe_metrics.get("pass_rate"),
                            "rejection_reasons": item.rejection_reasons,
                        }
                        for item in result.ranked()[:10]
                    ],
                }
            ),
            indent=2,
            sort_keys=True,
        ),
        encoding="utf-8",
    )
    return str(md_path)
