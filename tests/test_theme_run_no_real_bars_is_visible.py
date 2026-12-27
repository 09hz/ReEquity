"""A Theme run with no real bars is blocked, not reported as a result.

bd ReEquity-1nh, ported from the Research Loop onto Auto Lab's Theme run mode
(bd ReEquity-3d0.7). The default symbols AMD,NVDA,SMH once had no cached bars,
and the Research Loop fell back to a hash proxy for EVERY candidate, so the UI
showed fabricated rejections that read like tested-and-lost strategies.

A Theme run now marks such a run ``status="NO_REAL_BARS"`` with every missing
symbol listed, backtests nothing (there is no proxy to stand in), has no
survivors, and leads its report, memory feedback and UI with a blocking
warning. It never downloads: bars are read through Auto Lab's loader with
``local_only``.
"""

from __future__ import annotations

import json
import sys
import types
from pathlib import Path

import pytest
from theme_run_support import cache_bars, temp_live_root, theme_config

from services.ai.auto_lab_orchestrator.theme_runner import run_theme


@pytest.fixture
def no_bars_run(tmp_path):
    live = temp_live_root(tmp_path)
    return live, run_theme(theme_config(live, ["AMD", "NVDA"]))


def test_run_without_bars_is_marked_no_real_bars(no_bars_run):
    _, result = no_bars_run

    assert result.status == "NO_REAL_BARS"
    # Nothing was backtested, and nothing pretends to have been.
    assert result.evaluation_basis == "none"
    # Every missing symbol is listed, not only the first one hit.
    assert result.missing_bars_symbols == ["AMD", "NVDA"]


def test_run_without_bars_has_no_survivors(no_bars_run):
    _, result = no_bars_run
    assert result.survivors == []
    assert any("NVDA" in error and "no real bars" in error.lower() for error in result.errors)


def test_run_without_bars_backtests_nothing(no_bars_run):
    """No proxy numbers: every candidate is UNTESTED with no score."""
    _, result = no_bars_run
    assert len(result.evaluations) == 5
    for evaluation in result.evaluations:
        assert evaluation.status == "UNTESTED"
        assert evaluation.score is None
        assert evaluation.symbol_results == []
        assert evaluation.aggregate_metrics["evaluation_source"] == "not_backtested"


def test_result_payload_carries_the_markers(no_bars_run):
    _, result = no_bars_run
    payload = result.to_dict()
    assert payload["status"] == "NO_REAL_BARS"
    assert payload["evaluation_basis"] == "none"
    assert payload["missing_bars_symbols"] == ["AMD", "NVDA"]

    on_disk = json.loads(Path(result.report_paths["json"]).read_text(encoding="utf-8"))
    assert on_disk["missing_bars_symbols"] == ["AMD", "NVDA"]


def test_report_leads_with_a_blocking_warning(no_bars_run):
    _, result = no_bars_run
    markdown = Path(result.report_paths["markdown"]).read_text(encoding="utf-8")

    head = markdown.split("## Executive summary")[0]
    assert "NO REAL BARS" in head
    assert "AMD, NVDA" in head
    assert "nothing was backtested" in head.lower()


def test_memory_feedback_draws_no_lessons(no_bars_run):
    _, result = no_bars_run
    feedback = Path(result.feedback_path).read_text(encoding="utf-8")

    assert "NO REAL BARS" in feedback
    assert "Avoid/rework candidates" not in feedback


def test_only_the_missing_symbol_is_listed(tmp_path, bars):
    live = temp_live_root(tmp_path)
    cache_bars(live, "AMD", bars)

    result = run_theme(theme_config(live, ["AMD", "NVDA"]))

    assert result.status == "NO_REAL_BARS"
    assert result.missing_bars_symbols == ["NVDA"]
    # Blocked means blocked: the symbol that HAS bars is not backtested alone.
    assert all(evaluation.symbol_results == [] for evaluation in result.evaluations)


def test_a_theme_run_never_downloads(tmp_path, monkeypatch):
    calls: list = []
    module = types.ModuleType("yfinance")

    def download(**kwargs):
        calls.append(kwargs)
        raise AssertionError("a Theme run reached yfinance")

    module.download = download  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "yfinance", module)
    live = temp_live_root(tmp_path)

    result = run_theme(theme_config(live, ["AMD"]))

    assert result.status == "NO_REAL_BARS"
    assert calls == []
    assert not (live / "data" / "market_bars").exists()


def test_ui_shows_a_blocking_banner_and_status(no_bars_run):
    from ui.auto_lab_ui import theme_run_banner, theme_run_status_message

    _, result = no_bars_run

    banner = theme_run_banner(result)
    assert banner is not None
    text = str(banner)
    assert "NO REAL BARS" in text and "AMD, NVDA" in text

    status = theme_run_status_message(result)
    assert status.startswith("BLOCKED")
    assert "AMD, NVDA" in status


def test_ui_has_no_blocking_banner_when_every_symbol_has_bars(tmp_path, bars):
    from ui.auto_lab_ui import theme_run_banner

    live = temp_live_root(tmp_path)
    cache_bars(live, "AMD", bars)
    result = run_theme(theme_config(live, ["AMD"]))

    assert result.missing_bars_symbols == []
    assert result.status in {"PASS", "WARN"}
    assert theme_run_banner(result) is None
