"""The replay range progress bar reports the loader, never the wall clock.

bd ReEquity-9w1: while a range job had reported nothing, the UI ramped a
percentage from elapsed time, so a hung loader looked like one nearly done.

No network and no IBKR: the provider is an in-memory stub and every cache write
goes to ``tmp_path``.
"""
from __future__ import annotations

import re
import threading
import time

import pandas as pd
import pytest

from callbacks_common import _replay_job_display_percent, _replay_job_progress_children
from core.ReplayModule import ReplayEngine
from services.bar_store import BarStore
from services.replay.range_job_manager import (
    ReplayRangeJobManager,
    ReplayRangeJobRequest,
    ReplayRangeJobSnapshot,
)
from services.replay_service import ReplayService

# Monday through Friday.
START, END = "2025-03-03", "2025-03-07"
DAYS = ["2025-03-03", "2025-03-04", "2025-03-05", "2025-03-06", "2025-03-07"]


class _DailyBars:
    """One daily bar per requested day; ``failing`` days raise."""

    def __init__(self, failing: tuple[str, ...] = ()) -> None:
        self.failing = failing

    def sanitize_symbol(self, symbol: str) -> str:
        return symbol.upper().strip()

    def get_history(self, *, symbol, timeframe, start, end):
        if start.date().isoformat() in self.failing:
            raise RuntimeError("no data")
        return pd.DataFrame(
            [{"time": start, "open": 1.0, "high": 2.0, "low": 0.5, "close": 1.5, "volume": 10}]
        )


def _service(root, **provider_kwargs) -> ReplayService:
    return ReplayService(_DailyBars(**provider_kwargs), ReplayEngine(), BarStore(root))


def _load(service: ReplayService, **kwargs) -> pd.DataFrame:
    return service.load_date_range("MSFT", START, END, timeframe="1 day", **kwargs)


def _recorder():
    calls: list[tuple[int, int, str]] = []
    return calls, lambda current, total, message: calls.append((current, total, message))


def test_progress_is_reported_once_per_day(tmp_path) -> None:
    calls, progress = _recorder()
    _load(_service(tmp_path), progress=progress)

    assert [current for current, _, _ in calls] == [1, 2, 3, 4, 5]
    assert {total for _, total, _ in calls} == {5}
    for day, (_, _, message) in zip(DAYS, calls):
        assert message.startswith(f"{day} loaded")
    assert "loading 2025-03-04" in calls[0][2]


def test_a_skipped_day_still_counts(tmp_path) -> None:
    calls, progress = _recorder()
    service = _service(tmp_path, failing=("2025-03-05",))
    # One missing interior day is within what the range span check tolerates.
    bars = _load(service, progress=progress)

    assert len(bars) == 4
    assert [current for current, _, _ in calls] == [1, 2, 3, 4, 5]
    assert calls[2][2].startswith("2025-03-05 skipped")


@pytest.mark.parametrize("cache", ["memory", "disk"])
def test_a_cache_hit_reports_completion_only(tmp_path, cache) -> None:
    first = _service(tmp_path)
    _load(first)
    service = first if cache == "memory" else _service(tmp_path)

    calls, progress = _recorder()
    _load(service, progress=progress)

    assert [(current, total) for current, total, _ in calls] == [(5, 5)]


def test_progress_is_optional_and_does_not_change_the_result(tmp_path) -> None:
    without = _load(_service(tmp_path / "a"))
    with_progress = _load(_service(tmp_path / "b"), progress=_recorder()[1])

    assert len(without) == 5
    pd.testing.assert_frame_equal(without, with_progress)


def _wait(manager: ReplayRangeJobManager, job_id: str, predicate):
    deadline = time.monotonic() + 10
    while time.monotonic() < deadline:
        snapshot = manager.get(job_id)
        if predicate(snapshot):
            return snapshot
        time.sleep(0.01)
    pytest.fail(f"job never reached the expected state: {manager.get(job_id)}")


def test_the_job_reports_real_days_to_the_snapshot(tmp_path) -> None:
    gate = threading.Event()
    provider = _DailyBars()
    original = provider.get_history

    def blocking(**kwargs):
        if kwargs["start"].date().isoformat() == "2025-03-05":
            assert gate.wait(10)
        return original(**kwargs)

    provider.get_history = blocking
    service = ReplayService(provider, ReplayEngine(), BarStore(tmp_path))
    manager = ReplayRangeJobManager()
    job = manager.start_for_replay_service(
        replay_service=service, symbol="MSFT", timeframe="1 day", start_date=START, end_date=END
    )

    try:
        midway = _wait(manager, job.job_id, lambda s: s.progress_current == 2)
        assert midway.progress_total == 5
        assert midway.percent == 40.0
        assert "loading 2025-03-05" in midway.message
    finally:
        gate.set()

    done = _wait(manager, job.job_id, lambda s: s.done)
    assert done.status == "succeeded", done.error
    assert (done.progress_current, done.progress_total) == (5, 5)


def _snapshot(status="running", current=0, total=1) -> ReplayRangeJobSnapshot:
    return ReplayRangeJobSnapshot(
        job_id="job",
        status=status,
        request=ReplayRangeJobRequest("MSFT", "1 min", START, END),
        created_at="2020-01-01T00:00:00+00:00",
        started_at="2020-01-01T00:00:00+00:00",
        finished_at=None,
        progress_current=current,
        progress_total=total,
        percent=100.0 * current / total,
        message="Loading...",
    )


def _walk(component):
    yield component
    children = getattr(component, "children", None)
    if not isinstance(children, (list, tuple)):
        children = [] if children is None else [children]
    for child in children:
        yield from _walk(child)


def _rendered(snapshot) -> tuple[str, str]:
    """(all visible text, all class names) of the progress panel."""
    nodes = list(_walk(_replay_job_progress_children(snapshot)))
    text = " ".join(node for node in nodes if isinstance(node, str))
    classes = " ".join(getattr(node, "className", None) or "" for node in nodes)
    return text, classes


@pytest.mark.parametrize("status", ["queued", "running"])
@pytest.mark.parametrize("total", [1, 5])
def test_no_percentage_until_the_loader_reports_one(status, total) -> None:
    snapshot = _snapshot(status=status, total=total)
    assert _replay_job_display_percent(snapshot) is None

    text, classes = _rendered(snapshot)
    assert not re.search(r"\d\s*%", text)
    assert "replay-range-progress-indeterminate" in classes
    assert "replay-range-progress-fill" not in classes
    assert "Loading..." in text


def test_measured_progress_is_shown() -> None:
    text, classes = _rendered(_snapshot(current=3, total=5))

    assert "60%" in text
    assert "3/5 days" in text
    assert "replay-range-progress-fill" in classes
    assert "indeterminate" not in classes


@pytest.mark.parametrize("status", ["failed", "cancelled", "timed_out"])
def test_an_ended_job_with_no_progress_does_not_look_busy(status) -> None:
    text, classes = _rendered(_snapshot(status=status))

    assert not re.search(r"\d\s*%", text)
    assert "indeterminate" not in classes


def test_the_poll_callback_addresses_ids_that_exist(app_module) -> None:
    """suppress_callback_exceptions=True makes a renamed id fail silently."""
    layout_ids = {
        node.id
        for node in _walk(app_module.app.layout)
        if isinstance(getattr(node, "id", None), str)
    }
    polls = [
        (output, spec)
        for output, spec in app_module.app.callback_map.items()
        if "replay-range-progress.children" in output
    ]
    assert len(polls) == 1, "the range progress callback is not registered"

    output, spec = polls[0]
    addressed = {dep["id"] for dep in list(spec["inputs"]) + list(spec.get("state", []))}
    # Multi-output keys look like "..a.prop...b.prop.."; duplicates add "@hash".
    addressed |= {token.rsplit(".", 1)[0] for token in output.strip(".").split("...")}

    assert "replay-range-progress" in layout_ids
    assert not addressed - layout_ids, f"ids missing from the layout: {addressed - layout_ids}"
