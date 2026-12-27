"""A Research Loop run with no real bars must not look like a real result.

bd ReEquity-1nh. The default symbols AMD,NVDA,SMH had no cached bars, so
``bars_adapter`` correctly refused to fetch or synthesise, and ``hybrid_safe``
then fell back to the hash proxy for EVERY candidate. The run came back as an
ordinary ``WARN`` with a list of REJECT rows (and, by the luck of the hash,
sometimes PASS survivors), so the UI and report showed fabricated rejections
that read exactly like tested-and-lost strategies.

The run is now marked ``status="NO_REAL_BARS"`` with the missing symbols
listed and ``evaluation_basis="proxy"``; it has no survivors; and the report,
memory feedback and UI lead with a blocking warning. The loop still does not
download anything: bars are cached through Auto Lab (bootstrap_bars_csv).
"""

from __future__ import annotations

import json
from pathlib import Path

import pandas as pd
import pytest

from services.research_loop.models import ResearchLoopConfig
from services.research_loop.orchestrator import run_research_loop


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


def _run(repo: Path, symbols: list[str], mode: str = "hybrid_safe"):
    config = ResearchLoopConfig(
        symbols=symbols,
        max_candidates=5,
        min_trades=1,
        evaluation_mode=mode,
        repo_root=str(repo),
    )
    return run_research_loop(config)


@pytest.fixture
def no_bars_run(tmp_path):
    repo = _temp_repo(tmp_path)
    return repo, _run(repo, ["AMD", "NVDA"])


def test_run_without_bars_is_marked_no_real_bars(no_bars_run):
    _, result = no_bars_run

    assert result.status == "NO_REAL_BARS"
    assert result.evaluation_basis == "proxy"
    # Every missing symbol is listed, not only the first one the adapter hit.
    assert result.missing_bars_symbols == ["AMD", "NVDA"]


def test_run_without_bars_has_no_survivors(no_bars_run):
    _, result = no_bars_run
    assert result.survivors == []
    assert any("NVDA" in error and "no real bars" in error.lower() for error in result.errors)


def test_result_payload_carries_the_markers(no_bars_run):
    _, result = no_bars_run
    payload = result.to_dict()
    assert payload["status"] == "NO_REAL_BARS"
    assert payload["evaluation_basis"] == "proxy"
    assert payload["missing_bars_symbols"] == ["AMD", "NVDA"]

    on_disk = json.loads(Path(result.report_paths["json"]).read_text(encoding="utf-8"))
    assert on_disk["missing_bars_symbols"] == ["AMD", "NVDA"]


def test_report_leads_with_a_blocking_warning(no_bars_run):
    _, result = no_bars_run
    markdown = Path(result.report_paths["markdown"]).read_text(encoding="utf-8")

    head = markdown.split("## Executive summary")[0]
    assert "NO REAL BARS" in head
    assert "AMD, NVDA" in head
    assert "proxy" in head.lower()


def test_memory_feedback_draws_no_lessons_from_proxy_scores(no_bars_run):
    _, result = no_bars_run
    feedback = Path(result.feedback_path).read_text(encoding="utf-8")

    assert "NO REAL BARS" in feedback
    assert "Avoid/rework candidates" not in feedback


def test_only_the_missing_symbol_is_listed(tmp_path, bars):
    repo = _temp_repo(tmp_path)
    _cache_bars(repo, "AMD", bars)

    result = _run(repo, ["AMD", "NVDA"])

    assert result.status == "NO_REAL_BARS"
    assert result.missing_bars_symbols == ["NVDA"]


def test_real_required_also_reports_the_missing_symbols(tmp_path):
    repo = _temp_repo(tmp_path)
    result = _run(repo, ["AMD"], mode="real_required")

    assert result.status == "NO_REAL_BARS"
    assert result.missing_bars_symbols == ["AMD"]


def test_explicit_proxy_mode_is_labelled_but_not_blocked(tmp_path):
    """Proxy was asked for, so nothing is missing; the basis is still stated."""
    repo = _temp_repo(tmp_path)
    result = _run(repo, ["AMD"], mode="proxy")

    assert result.status in {"PASS", "WARN"}
    assert result.evaluation_basis == "proxy"
    assert result.missing_bars_symbols == []


def test_ui_shows_a_blocking_banner_and_status(no_bars_run):
    from services.research_loop.ui_callbacks import run_status_message, run_warning_banner

    _, result = no_bars_run

    banner = run_warning_banner(result)
    assert banner is not None
    text = str(banner)
    assert "NO REAL BARS" in text and "AMD, NVDA" in text

    status = run_status_message(result)
    assert status.startswith("BLOCKED")
    assert "AMD, NVDA" in status


def test_ui_has_no_blocking_banner_when_every_symbol_has_bars(tmp_path, bars):
    from services.research_loop.ui_callbacks import run_warning_banner

    repo = _temp_repo(tmp_path)
    _cache_bars(repo, "AMD", bars)
    result = _run(repo, ["AMD"])

    assert result.missing_bars_symbols == []
    assert result.status in {"PASS", "WARN"}
    assert run_warning_banner(result) is None
