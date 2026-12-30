"""Two Auto Lab report CLIs were deleted by owner decision (bd ReEquity-0ih.5).

``execution_quality_from_run.py`` and ``strategy_trace_from_run.py`` were
one-shot command-line wrappers that re-read the newest run directory under
``Live/data/auto_lab_runs`` and printed a report. Nothing imported either one:
they survived the reachability measurement only as "hand-invoked tool, keep",
and the owner's call on 2026-12-29 was to delete them (the engines they wrapped
-- ``execution_quality`` and ``strategy_trace`` -- stay, and Auto Lab reaches
those directly).

The guard exists because a deleted CLI is the easiest thing in this repo to
resurrect: it has no callers to notice it is back, so it would quietly become a
second way to render a run (AGENTS.md rule 6). ``importable_code_remains``
rather than ``find_spec`` -- see tests/deleted_code.py for why.
"""

from __future__ import annotations

import pytest

from deleted_code import importable_code_remains

DELETED = [
    "services.ai.auto_lab_orchestrator.execution_quality_from_run",
    "services.ai.auto_lab_orchestrator.strategy_trace_from_run",
]

#: What they wrapped. Deleting the wrapper must not take the engine with it.
KEPT = [
    "services.ai.auto_lab_orchestrator.execution_quality",
    "services.ai.auto_lab_orchestrator.strategy_trace",
    # Owner call in the same decision: this one stays, as a candidate feed for
    # the Health panel.
    "services.market_data.provider_health",
]


@pytest.mark.parametrize("name", DELETED)
def test_the_run_report_cli_is_not_importable(name):
    assert not importable_code_remains(name), f"{name} was deleted (bd ReEquity-0ih.5) and is back"


@pytest.mark.parametrize("name", KEPT)
def test_what_the_same_decision_kept_is_still_here(name):
    assert importable_code_remains(name), f"{name} was kept by bd ReEquity-0ih.5 and is gone"
