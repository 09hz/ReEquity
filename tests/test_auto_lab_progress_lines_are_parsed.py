"""Runner progress lines are machine-readable; ordinary output is not progress."""

from __future__ import annotations

from services.ai.auto_lab_orchestrator.auto_lab_main_callbacks import parse_auto_lab_progress


def test_a_progress_line_yields_percent_stage_and_message():
    assert parse_auto_lab_progress("AUTOLAB_PROGRESS|37.5|test_3|Rolling window 2/4") == {
        "percent": 37.5,
        "stage": "test_3",
        "message": "Rolling window 2/4",
    }


def test_ordinary_output_is_not_progress():
    assert parse_auto_lab_progress("ordinary output") is None
