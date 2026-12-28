"""A research run's artifacts are attached to the run, so Experiments can show them.

bd ReEquity-3d0.6. Measured on the owner's live catalog before this change: all
200 ``data_artifacts`` rows had an empty ``run_id``, and joining on
``artifact_id`` found 1 of 9 strategy_runs, 2 of 8 experiment_runs and no
backtest_runs. Three writer-side causes, each pinned below:

* a Theme run recorded its report's FILE PATH as every row's artifact_id;
* Universe / Walk-Forward captures keyed the experiment by the capture
  artifact (``exp_<id>``) while the run's own files declare the runner's id,
  and captured into the working directory instead of the run's live root;
* Markdown reports carry no run id at all, so the scan left them orphaned.

Every test works in a throwaway checkout under ``tmp_path``; nothing touches
the real ``Live/data``.
"""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path

import pytest
from theme_run_support import temp_live_root, theme_config

from services.data_catalog.data_library_queries import ensure_catalog, query_artifacts
from services.data_catalog.scanner import (
    RUN_ID_INFERRED_FROM,
    path_artifact_id,
    scan_data_folder,
)
from services.experiments.queries import list_runs, load_run_detail


def _scan(live: Path) -> dict:
    return scan_data_folder(live, store=ensure_catalog(live))


def _names(detail: dict) -> set[str]:
    return {item["file_name"] for item in detail["artifacts"]}


def _catalog(live: Path) -> Path:
    return live / "data" / "catalog" / "data_catalog.sqlite"


@pytest.fixture
def capture_on(monkeypatch):
    """The suite disables capture in conftest; these tests exercise it."""
    monkeypatch.setenv("ALGOTRADER_ENABLE_QUANT_WIRING", "1")
    monkeypatch.setenv("ALGOTRADER_ENABLE_DIRECT_PRODUCER_WIRING", "1")


# ---------------------------------------------------------------------------
# Theme runs (Auto Lab, module=auto_lab_theme)
# ---------------------------------------------------------------------------


@pytest.fixture
def theme_run(tmp_path):
    from services.ai.auto_lab_orchestrator.theme_runner import run_theme

    live = temp_live_root(tmp_path)
    # No cached bars: a blocked run still writes its reports and its rows,
    # and runs in well under a second.
    result = run_theme(theme_config(live, ["AMD", "NVDA"]))
    _scan(live)
    return live, result


def test_a_theme_run_lists_every_file_it_wrote(theme_run):
    live, result = theme_run
    detail = load_run_detail(repo_root=live.parent, kind="experiment", row_id=result.run_id)

    assert detail["found"], detail["errors"]
    assert detail["experiment"]["module"] == "auto_lab_theme"
    assert {
        "theme_report.json",
        "theme_report.md",
        f"{result.run_id}_feedback.json",
        f"{result.run_id}_feedback.md",
    } <= _names(detail)


def test_every_row_of_a_theme_run_reaches_the_run_artifacts(theme_run):
    """A strategy row opens the same run as its experiment row."""
    live, result = theme_run
    strategies = list_runs(repo_root=live.parent, kind="strategy")["runs"]
    assert strategies and all(row["module"] == "auto_lab_theme" for row in strategies)

    detail = load_run_detail(repo_root=live.parent, kind="strategy", row_id=strategies[0]["run_id"])
    assert detail["experiment_id"] == result.run_id
    assert "theme_report.md" in _names(detail)


def test_theme_rows_record_the_report_catalog_id_not_its_path(theme_run):
    live, result = theme_run
    report = Path(result.report_paths["json"])
    with sqlite3.connect(_catalog(live)) as conn:
        recorded = {row[0] for row in conn.execute("SELECT artifact_id FROM experiment_runs")}
        catalogued = conn.execute(
            "SELECT artifact_id FROM data_artifacts WHERE file_name = 'theme_report.json'"
        ).fetchone()[0]
    assert recorded == {catalogued}
    assert catalogued == path_artifact_id(report.resolve(), live.resolve())


def test_reading_a_run_does_not_touch_the_catalog(theme_run):
    live, result = theme_run
    before = _catalog(live).read_bytes()
    load_run_detail(repo_root=live.parent, kind="experiment", row_id=result.run_id)
    list_runs(repo_root=live.parent)
    assert _catalog(live).read_bytes() == before


# ---------------------------------------------------------------------------
# Universe / Walk-Forward runs (capture_research_run)
# ---------------------------------------------------------------------------


def _fake_repo(tmp_path: Path) -> Path:
    live = tmp_path / "repo" / "Live"
    (live / "data" / "catalog").mkdir(parents=True)
    (live / "app.py").write_text("# temp app\n", encoding="utf-8")
    return live


def _universe_run_dir(live: Path, run_id: str) -> Path:
    run_dir = live / "data" / "auto_lab_universe_runs" / run_id
    run_dir.mkdir(parents=True)
    (run_dir / "universe_results.json").write_text(
        json.dumps({"universe_run_id": run_id, "symbols": ["AMD"]}), encoding="utf-8"
    )
    (run_dir / "universe_report.md").write_text("# Universe report\n", encoding="utf-8")
    return run_dir


def test_a_captured_run_is_keyed_by_the_runner_id(tmp_path, capture_on):
    from services.quant_schema.capture_api import capture_research_run

    live = _fake_repo(tmp_path)
    _universe_run_dir(live, "universe_T1")
    capture = capture_research_run(
        category="universe",
        payload={"universe_run_id": "universe_T1", "symbols": ["AMD"]},
        reason="pytest: a universe run",
        source="tests.test_runs_record_their_artifacts",
        extra={"universe_run_id": "universe_T1"},
        repo_root=live.parent,
        run_id="universe_T1",
    )
    assert capture is not None and capture.status == "captured", capture
    _scan(live)

    detail = load_run_detail(repo_root=live.parent, kind="experiment", row_id="universe_T1")
    assert detail["found"], detail["errors"]
    names = _names(detail)
    assert {"universe_results.json", "universe_report.md"} <= names
    assert any(name.endswith(f"{capture.artifact_id}.json") for name in names), names


def test_a_legacy_capture_reaches_its_run_directory_through_the_declared_id(tmp_path, capture_on):
    """Rows written before the fix: experiment ``exp_<artifact id>``, no run_id.

    The capture document is recorded by artifact_id and declares the runner's
    id in its context; the run directory declares the same id. That declared
    id, not a name match, joins them.
    """
    from services.quant_schema.capture_api import capture_research_run

    live = _fake_repo(tmp_path)
    _universe_run_dir(live, "universe_OLD")
    capture = capture_research_run(
        category="universe",
        payload={"universe_run_id": "universe_OLD", "symbols": ["AMD"]},
        reason="pytest: a pre-3d0.6 universe run",
        source="tests.test_runs_record_their_artifacts",
        extra={"universe_run_id": "universe_OLD"},
        repo_root=live.parent,
    )
    assert capture.status == "captured", capture
    _scan(live)

    universe = list_runs(repo_root=live.parent, kind="universe")["runs"]
    assert [row["experiment_id"] for row in universe] == [f"exp_{capture.artifact_id}"]
    detail = load_run_detail(repo_root=live.parent, kind="universe", row_id=universe[0]["run_id"])
    assert {"universe_results.json", "universe_report.md"} <= _names(detail)


def test_a_walk_forward_cli_run_records_its_artifacts_against_itself(
    tmp_path, monkeypatch, capture_on
):
    """End to end through walk_forward_runner.main(), capture enabled."""
    from services.ai.auto_lab_orchestrator import walk_forward_runner
    from services.ai.auto_lab_orchestrator.bars_bootstrapper import output_csv_path
    from services.ai.auto_lab_orchestrator.data_adapters import write_sample_csv

    live = _fake_repo(tmp_path)
    for symbol in ["AMD", "NVDA"]:
        write_sample_csv(
            output_csv_path(live, symbol=symbol, timeframe="1d"), symbol=symbol, days=260
        )
    # The capture used to land in the WORKING DIRECTORY's checkout, not the
    # run's. Run from an unrelated directory so that would be caught.
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    monkeypatch.chdir(elsewhere)
    monkeypatch.setattr(walk_forward_runner, "_bootstrap_import_path", lambda: live)
    monkeypatch.setattr(
        "sys.argv",
        [
            "walk_forward_runner.py",
            "--symbols",
            "AMD,NVDA",
            "--run-id",
            "walk_forward_T1",
            "--train-start",
            "2024-01-01",
            "--train-end",
            "2024-05-31",
            "--test-start",
            "2024-06-01",
            "--test-end",
            "2024-09-17",
            "--local-only",
            "--top-n-per-symbol",
            "2",
            "--max-total-runs-per-symbol",
            "6",
            "--max-mutations-per-parent",
            "2",
            "--continue-on-error",
            "--no-cache",
            "--no-universe-packet",
            "--holdout-pct",
            "20",
            "--holdout-min-bars",
            "20",
            "--workers",
            "1",
        ],
    )
    assert walk_forward_runner.main() == 0
    assert not list(elsewhere.rglob("*")), "the capture was written outside the run's checkout"
    _scan(live)

    detail = load_run_detail(repo_root=live.parent, kind="experiment", row_id="walk_forward_T1")
    assert detail["found"], detail["errors"]
    assert {
        "walk_forward_universe_results.json",
        "walk_forward_universe_report.md",
        "paper_review_queue.md",
    } <= _names(detail)


# ---------------------------------------------------------------------------
# Rescan: legacy rows are attached where the evidence exists, nowhere else
# ---------------------------------------------------------------------------


@pytest.fixture
def legacy_tree(tmp_path):
    live = _fake_repo(tmp_path)
    _universe_run_dir(live, "universe_LEGACY")
    feedback = live / "data" / "auto_lab_memory_feedback"
    feedback.mkdir(parents=True)
    (feedback / "theme_X_feedback.json").write_text(
        json.dumps({"run_id": "theme_X"}), encoding="utf-8"
    )
    (feedback / "theme_X_feedback.md").write_text("# feedback\n", encoding="utf-8")
    # Looks like a run directory, but nothing in it declares that id.
    lookalike = live / "data" / "auto_lab_universe_runs" / "universe_FAKE"
    lookalike.mkdir(parents=True)
    (lookalike / "universe_report.md").write_text("# not attributable\n", encoding="utf-8")
    reports = live / "data" / "reports"
    reports.mkdir(parents=True)
    (reports / "note.md").write_text("# a note outside any run\n", encoding="utf-8")
    # A file that declares its OWN run must keep it, even inside another run's dir.
    (live / "data" / "auto_lab_universe_runs" / "universe_LEGACY" / "other.json").write_text(
        json.dumps({"run_id": "something_else"}), encoding="utf-8"
    )

    _scan(live)
    # Make the markdown rows look the way the pre-3d0.6 scanner left them.
    with sqlite3.connect(_catalog(live)) as conn:
        conn.execute(
            "UPDATE data_artifacts SET run_id = '', metadata_json = "
            "json_remove(metadata_json, '$.run_id_inferred_from') WHERE extension = 'md'"
        )
    return live


def _run_ids(live: Path) -> dict[str, tuple[str, dict]]:
    with sqlite3.connect(_catalog(live)) as conn:
        return {
            path: (run_id or "", json.loads(meta or "{}"))
            for path, run_id, meta in conn.execute(
                "SELECT file_path, run_id, metadata_json FROM data_artifacts"
            )
        }


def test_a_rescan_attaches_inferable_legacy_artifacts(legacy_tree):
    result = _scan(legacy_tree)
    rows = _run_ids(legacy_tree)

    assert result["runs_attached"] == 2
    report_id, report_meta = rows["data/auto_lab_universe_runs/universe_LEGACY/universe_report.md"]
    assert report_id == "universe_LEGACY"
    assert report_meta[RUN_ID_INFERRED_FROM] == (
        "run_directory:data/auto_lab_universe_runs/universe_LEGACY"
    )
    feedback_id, feedback_meta = rows["data/auto_lab_memory_feedback/theme_X_feedback.md"]
    assert feedback_id == "theme_X"
    assert feedback_meta[RUN_ID_INFERRED_FROM].startswith("sidecar:")


def test_a_rescan_leaves_unattributable_artifacts_unattached(legacy_tree):
    _scan(legacy_tree)
    rows = _run_ids(legacy_tree)

    assert rows["data/auto_lab_universe_runs/universe_FAKE/universe_report.md"][0] == ""
    assert rows["data/reports/note.md"][0] == ""
    assert rows["data/auto_lab_universe_runs/universe_LEGACY/other.json"][0] == "something_else"

    listed = {item["file_path"] for item in query_artifacts(live_root=legacy_tree, limit=500)}
    assert {
        "data/auto_lab_universe_runs/universe_FAKE/universe_report.md",
        "data/reports/note.md",
    } <= listed, "unattached artifacts must stay browsable"
