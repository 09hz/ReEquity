"""Ask before the browser tab closes while a background job is running.

Closing or reloading the tab does not stop a background job: its worker is a
daemon thread (``background_job_manager``) that keeps running and keeps its
slot. Losing the tab mid-load used to lose the only handle to the job too
(bd ReEquity-guc). The polls now reattach a reopened tab, and this guard makes
the accidental close itself rarer.

The guard is armed ONLY while a job is active. A dialog that appears on every
close trains the user to dismiss it, which is how the one that matters gets
ignored. Browsers ignore custom text in this dialog and show their own wording;
the guard controls only whether it appears.

Whether a job is active is asked of the job MANAGERS, not read from the
browser's job stores. The replay store is only refreshed by a poll that runs on
the Watch tab, so after a range load failed while the user was on another tab
it would still say "running" -- and a store-driven guard would stay armed
forever on exactly the failure path. The managers already turn a failed,
timed-out or dead worker into a terminal status (their sweep runs on every
``active_jobs()`` call), so asking them disarms on every way a job can end.

The beforeunload listener itself is ``Live/assets/leave_guard.js``; Dash serves
that directory automatically.
"""
from __future__ import annotations

from typing import Any, Iterable


ARMED_STORE_ID = "leave-guard-armed"
POLL_ID = "leave-guard-poll"
POLL_INTERVAL_MS = 1000

# The job stores whose writes mean "a job may just have started or ended".
# Listening to them arms the guard the moment a load starts instead of on the
# next poll tick.
JOB_STORE_IDS = ("replay-range-job-store", "data-library-scan-job-store")


def guarded_job_managers() -> list[Any]:
    """Every manager whose active job would be lost by closing the tab."""
    from services.data_catalog.scan_job_manager import get_catalog_scan_job_manager
    from services.replay.range_job_manager import get_replay_range_job_manager

    return [get_replay_range_job_manager(), get_catalog_scan_job_manager()]


def leaving_would_abandon_a_job(managers: Iterable[Any]) -> bool:
    """True while any manager reports a queued or running job.

    A manager that cannot answer does not arm the guard: a broken manager must
    not leave the user with a leave-site dialog they can never get rid of.
    """
    for manager in managers:
        try:
            if manager.active_jobs():
                return True
        except Exception:
            continue
    return False


def build_leave_guard_layout():
    from dash import dcc, html

    return html.Div(
        id="leave-guard-root",
        style={"display": "none"},
        children=[
            dcc.Store(id=ARMED_STORE_ID, data=False),
            dcc.Interval(id=POLL_ID, interval=POLL_INTERVAL_MS, n_intervals=0),
        ],
    )


def register_leave_guard_callbacks(app) -> None:
    if getattr(app, "_leave_guard_callbacks_registered", False):
        return
    setattr(app, "_leave_guard_callbacks_registered", True)

    from dash import ClientsideFunction, Input, Output, State, no_update

    @app.callback(
        Output(ARMED_STORE_ID, "data"),
        Input(POLL_ID, "n_intervals"),
        *[Input(store_id, "data") for store_id in JOB_STORE_IDS],
        State(ARMED_STORE_ID, "data"),
    )
    def _refresh_leave_guard(_n, *args):
        currently_armed = bool(args[-1])
        armed = leaving_would_abandon_a_job(guarded_job_managers())
        return no_update if armed == currently_armed else armed

    # No Output: the function only hands the flag to the beforeunload listener.
    app.clientside_callback(
        ClientsideFunction(namespace="leave_guard", function_name="setArmed"),
        Input(ARMED_STORE_ID, "data"),
    )
