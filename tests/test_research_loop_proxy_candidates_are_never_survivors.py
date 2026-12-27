"""A proxy-scored candidate in a hybrid run is never a survivor.

bd ReEquity-ygs. ``relative_strength_rotation`` cannot be written as a
single-symbol script, so in ``hybrid_safe`` the real adapter refuses it and the
pipeline used to fall back to the deterministic hash proxy. On real AMD/NVDA/SMH
bars that fallback came out ``PASS`` and was counted among the run's survivors
next to candidates the real BackTestEngine had actually tested. The proxy number
is fabricated, so it must never read as a real result.

Decision (orchestrator, following the owner's 1nh direction): in a hybrid run a
proxy-scored candidate gets an honest status — ``NOT_BACKTESTABLE`` when the
family cannot be expressed, ``UNTESTED`` when the real path did not run for any
other reason — is never a survivor, never moves the run status, stays visible in
the report and UI, and is excluded from memory-feedback lessons. Explicit
``evaluation_mode="proxy"`` is unchanged.
"""

from __future__ import annotations

import json
from pathlib import Path

import pandas as pd
import pytest

import services.research_loop.evaluation_pipeline as pipeline
from services.research_loop.models import ResearchLoopConfig
from services.research_loop.orchestrator import run_research_loop

ROTATION = "relative_strength_rotation"


def _temp_repo(tmp_path: Path) -> Path:
    repo = tmp_path / "repo"
    (repo / "Live" / "data" / "catalog").mkdir(parents=True)
    (repo / "Live" / "app.py").write_text("# temp app\n", encoding="utf-8")
    return repo


def _cache_bars(repo: Path, symbol: str, bars: pd.DataFrame) -> None:
    out = repo / "Live" / "data" / "market_bars"
    out.mkdir(parents=True, exist_ok=True)
    frame = bars.copy()
    frame["symbol"] = symbol
    frame.to_csv(out / f"{symbol}_1d.csv", index=False)


def _config(repo: Path, mode: str = "hybrid_safe") -> ResearchLoopConfig:
    # Five candidates: one per family, so relative_strength_rotation is in.
    return ResearchLoopConfig(
        symbols=["AMD"],
        max_candidates=5,
        min_trades=1,
        evaluation_mode=mode,
        repo_root=str(repo),
    )


@pytest.fixture
def proxy_always_passes(monkeypatch):
    """Make the hash proxy say PASS for everything it scores.

    The hash decides PASS or REJECT by luck of the candidate id; forcing PASS
    reproduces the 2026-12-26 run deterministically. The proxy's verdict must
    not matter.
    """
    real_score = pipeline.score_candidate

    def forced_pass(config, candidate):
        evaluation = real_score(config, candidate)
        evaluation.status = "PASS"
        evaluation.rejection_reasons = []
        return evaluation

    monkeypatch.setattr(pipeline, "score_candidate", forced_pass)


def _by_family(result, family):
    matches = [ev for ev in result.evaluations if ev.candidate.strategy_family == family]
    assert len(matches) == 1, [ev.candidate.strategy_family for ev in result.evaluations]
    return matches[0]


def test_inexpressible_family_is_not_backtestable_even_if_proxy_passes(
    tmp_path, bars, proxy_always_passes
):
    repo = _temp_repo(tmp_path)
    _cache_bars(repo, "AMD", bars)

    result = run_research_loop(_config(repo))
    rotation = _by_family(result, ROTATION)

    assert rotation.status == "NOT_BACKTESTABLE"
    assert rotation.status != "PASS"
    assert any("not expressible" in reason for reason in rotation.rejection_reasons)
    assert any("reference only" in reason for reason in rotation.rejection_reasons)
    # The proxy's own verdict is kept for reference, labelled as such.
    assert rotation.aggregate_metrics["proxy_status"] == "PASS"
    assert str(rotation.aggregate_metrics["evaluation_source"]).startswith("proxy")


def test_proxy_scored_candidate_is_never_a_survivor(tmp_path, bars, proxy_always_passes):
    repo = _temp_repo(tmp_path)
    _cache_bars(repo, "AMD", bars)

    result = run_research_loop(_config(repo))

    survivor_families = [ev.candidate.strategy_family for ev in result.survivors]
    assert ROTATION not in survivor_families
    for survivor in result.survivors:
        assert survivor.aggregate_metrics["evaluation_source"] == "real_backtest_engine_adapter"
    # Run status is decided by real survivors only.
    assert result.status == ("PASS" if result.survivors else "WARN")


def test_run_status_is_not_lifted_by_a_proxy_pass(tmp_path, bars, proxy_always_passes, monkeypatch):
    """With every real candidate rejected, a proxy PASS must not make the run PASS."""
    repo = _temp_repo(tmp_path)
    _cache_bars(repo, "AMD", bars)
    config = _config(repo)
    config.min_trades = 10_000  # no real candidate can clear this

    result = run_research_loop(config)

    assert result.survivors == []
    assert result.status == "WARN"


def test_any_hybrid_proxy_fallback_is_untested(tmp_path, bars, proxy_always_passes, monkeypatch):
    """A family that IS expressible but whose real run did not happen is UNTESTED."""
    repo = _temp_repo(tmp_path)
    _cache_bars(repo, "AMD", bars)
    monkeypatch.setattr(
        pipeline.SafeBackTestEngineAdapter,
        "evaluate_candidate",
        lambda self, config, candidate: (None, []),
    )

    result = run_research_loop(_config(repo))

    momentum = _by_family(result, "momentum_breakout")
    assert momentum.status == "UNTESTED"
    assert any("reference only" in reason for reason in momentum.rejection_reasons)
    assert _by_family(result, ROTATION).status == "NOT_BACKTESTABLE"
    assert result.survivors == []
    assert result.status == "WARN"


def test_proxy_scored_candidate_stays_visible_in_report_and_ui(tmp_path, bars, proxy_always_passes):
    from services.research_loop.ui_callbacks import top_candidate_row

    repo = _temp_repo(tmp_path)
    _cache_bars(repo, "AMD", bars)
    result = run_research_loop(_config(repo))

    payload = json.loads(Path(result.report_paths["json"]).read_text(encoding="utf-8"))
    statuses = {ev["candidate"]["strategy_family"]: ev["status"] for ev in payload["evaluations"]}
    assert statuses[ROTATION] == "NOT_BACKTESTABLE"
    assert ROTATION not in [ev["candidate"]["strategy_family"] for ev in payload["survivors"]]

    markdown = Path(result.report_paths["markdown"]).read_text(encoding="utf-8")
    assert "NOT_BACKTESTABLE" in markdown
    sections = [
        s
        for s in markdown.split("\n### ")
        if s.split("\n", 1)[0].count("Relative Strength Rotation")
    ]
    assert len(sections) == 1
    section = sections[0].split("\n## ", 1)[0]
    assert "Passed current proxy gates" not in section
    assert "Rejected because" not in section

    row = str(top_candidate_row(_by_family(result, ROTATION)))
    assert "NOT_BACKTESTABLE" in row


def test_memory_feedback_draws_no_lessons_from_proxy_scored_candidates(
    tmp_path, bars, proxy_always_passes
):
    repo = _temp_repo(tmp_path)
    _cache_bars(repo, "AMD", bars)
    result = run_research_loop(_config(repo))

    feedback = Path(result.feedback_path).read_text(encoding="utf-8")
    lessons = feedback.split("## Lessons for next loop", 1)[1].split("## Next", 1)[0]
    assert ROTATION not in lessons
    assert "not expressible" not in lessons
    assert "reference only" not in lessons


def test_explicit_proxy_mode_keeps_proxy_verdicts(tmp_path, proxy_always_passes):
    """evaluation_mode=proxy was asked for: proxy PASS stays PASS, labelled proxy."""
    repo = _temp_repo(tmp_path)
    result = run_research_loop(_config(repo, mode="proxy"))

    rotation = _by_family(result, ROTATION)
    assert rotation.status == "PASS"
    assert rotation.aggregate_metrics["evaluation_source"] == "proxy"
    assert ROTATION in [ev.candidate.strategy_family for ev in result.survivors]
