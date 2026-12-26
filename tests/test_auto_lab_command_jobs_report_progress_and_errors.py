"""Auto Lab runner subprocesses report progress, output and symbol errors.

``AutoLabCommandJobManager`` runs the Universe and Walk-Forward runners as
subprocesses. This is separate from ``services.jobs.background_job_manager``
(covered by test_background_job_manager.py), which runs in-process workers.
The commands here are tiny ``python -c`` scripts run in ``tmp_path``.
"""

from __future__ import annotations

import sys
import time

import pytest

from services.ai.auto_lab_orchestrator.auto_lab_main_callbacks import AutoLabCommandJobManager


def _wait_until_done(manager, job_id, timeout=10.0):
    deadline = time.monotonic() + timeout
    snapshot = manager.snapshot(job_id)
    while snapshot["status"] in {"queued", "running"} and time.monotonic() < deadline:
        time.sleep(0.02)
        snapshot = manager.snapshot(job_id)
    return snapshot


@pytest.fixture
def jobs(tmp_path):
    manager = AutoLabCommandJobManager(max_concurrent_jobs=2)
    universe = manager.start(
        kind="universe",
        label="Universe Auto Lab",
        cmd=[
            sys.executable,
            "-u",
            "-c",
            (
                "import time; "
                "print('AUTOLAB_PROGRESS|40|symbol|Testing AMD', flush=True); "
                "time.sleep(0.15); print('job output', flush=True)"
            ),
        ],
        cwd=tmp_path,
        run_dir=tmp_path / "universe-test-run",
    )
    walk = manager.start(
        kind="walk_forward",
        label="Walk-Forward Validation",
        cmd=[sys.executable, "-u", "-c", "print('errors: 1', flush=True)"],
        cwd=tmp_path,
        run_dir=tmp_path / "walk-test-run",
    )
    return manager, universe, walk


def test_a_universe_and_a_walk_forward_job_run_side_by_side(jobs):
    manager, universe, walk = jobs
    assert walk["job_id"] != universe["job_id"]
    assert len(manager.snapshots()) == 2
    assert universe["status"] in {"queued", "running"}


def test_a_finished_job_is_complete_and_progress_lines_are_not_output(jobs):
    manager, universe, _ = jobs
    completed = _wait_until_done(manager, universe["job_id"])
    assert completed["status"] == "completed"
    assert completed["percent"] == 100.0
    assert completed["return_code"] == 0
    assert "job output" in completed["output"]
    assert "AUTOLAB_PROGRESS" not in completed["output"].split("OUTPUT:", 1)[-1]
    assert completed["run_dir"].endswith("universe-test-run")


def test_an_errors_line_marks_the_job_completed_with_errors(jobs):
    manager, _, walk = jobs
    completed = _wait_until_done(manager, walk["job_id"])
    assert completed["status"] == "completed_with_errors"
    assert completed["error_count"] == 1
    assert completed["run_dir"].endswith("walk-test-run")
