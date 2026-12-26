"""The Auto Lab report loader shows the newest real run and ignores scratch dirs.

Ported from the hand-run ``auto_lab_ui_self_test.py`` (bd ReEquity-37j.7). That
script FAILED against current code: it wrote its fixture into
``_ui_self_test_universe`` / ``_ui_self_test_walk_forward`` and expected the
loader to pick them, but ``ui_report_loader.latest_dir`` deliberately skips any
directory whose name starts with ``_``. Those are scratch and contract
directories, and the same rule stops them from shadowing a real run in the UI.
The script was stale and the code is right, so this file ports the CURRENT
behaviour and pins the ``_`` rule explicitly.

The script also wrote into the real ``Live/data``. Here ``live_root`` is
``tmp_path``.
"""

from __future__ import annotations

import json
import os

from services.ai.auto_lab_orchestrator.ui_report_loader import (
    load_latest_universe_report,
    load_latest_walk_forward_report,
    summarize_paths,
)

UNIVERSE_FILES = (
    "symbol_leaderboard.md",
    "strategy_robustness_report.md",
    "top_universe_strategy_algorithm.md",
)
WALK_FORWARD_FILES = (
    "walk_forward_symbol_leaderboard.md",
    "overfit_warning_report.md",
    "top_walk_forward_strategy_algorithm.md",
)


def _universe_run(live_root, name, title, mtime):
    run_dir = live_root / "data" / "auto_lab_universe_runs" / name
    run_dir.mkdir(parents=True)
    (run_dir / "universe_report.md").write_text(f"# {title}\n", encoding="utf-8")
    for filename in UNIVERSE_FILES:
        (run_dir / filename).write_text("ok\n", encoding="utf-8")
    results = run_dir / "universe_results.json"
    results.write_text(json.dumps({"ok": True}), encoding="utf-8")
    os.utime(results, (mtime, mtime))
    return run_dir


def _walk_forward_run(live_root, name, title, mtime):
    run_dir = live_root / "data" / "auto_lab_walk_forward_runs" / name
    run_dir.mkdir(parents=True)
    (run_dir / "walk_forward_universe_report.md").write_text(f"# {title}\n", encoding="utf-8")
    for filename in WALK_FORWARD_FILES:
        (run_dir / filename).write_text("ok\n", encoding="utf-8")
    results = run_dir / "walk_forward_universe_results.json"
    results.write_text(json.dumps({"ok": True}), encoding="utf-8")
    os.utime(results, (mtime, mtime))
    return run_dir


def test_the_newest_universe_run_is_loaded(tmp_path):
    _universe_run(tmp_path, "universe_old", "Old Universe", 1_000)
    newest = _universe_run(tmp_path, "universe_new", "New Universe", 2_000)

    report = load_latest_universe_report(tmp_path)

    assert report["status"] == "ok"
    assert report["run_dir"] == str(newest)
    assert "New Universe" in report["report_md"]
    assert summarize_paths(report["paths"]) != "No report paths available."


def test_the_newest_walk_forward_run_is_loaded(tmp_path):
    _walk_forward_run(tmp_path, "wf_old", "Old Walk Forward", 1_000)
    newest = _walk_forward_run(tmp_path, "wf_new", "New Walk Forward", 2_000)

    report = load_latest_walk_forward_report(tmp_path)

    assert report["status"] == "ok"
    assert report["run_dir"] == str(newest)
    assert "New Walk Forward" in report["report_md"]
    assert summarize_paths(report["paths"]) != "No report paths available."


def test_underscore_scratch_dirs_never_shadow_a_real_run(tmp_path):
    real_universe = _universe_run(tmp_path, "universe_real", "Real Universe", 1_000)
    _universe_run(tmp_path, "_scratch_universe", "Scratch Universe", 9_000)
    real_wf = _walk_forward_run(tmp_path, "wf_real", "Real Walk Forward", 1_000)
    _walk_forward_run(tmp_path, "_scratch_wf", "Scratch Walk Forward", 9_000)

    assert load_latest_universe_report(tmp_path)["run_dir"] == str(real_universe)
    assert load_latest_walk_forward_report(tmp_path)["run_dir"] == str(real_wf)


def test_only_scratch_dirs_reads_as_missing(tmp_path):
    _universe_run(tmp_path, "_only_scratch", "Scratch", 1_000)
    assert load_latest_universe_report(tmp_path)["status"] == "missing"


def test_a_run_without_its_report_reads_as_missing(tmp_path):
    run_dir = _universe_run(tmp_path, "universe_partial", "Partial", 1_000)
    (run_dir / "universe_report.md").unlink()
    assert load_latest_universe_report(tmp_path)["status"] == "missing"


def test_no_runs_dir_reads_as_missing(tmp_path):
    assert load_latest_universe_report(tmp_path)["status"] == "missing"
    assert load_latest_walk_forward_report(tmp_path)["status"] == "missing"
