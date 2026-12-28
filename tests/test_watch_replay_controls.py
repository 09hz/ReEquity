"""Watch tab control-gating tests.

Protects the fix for bd ReEquity-xi0: the live-market guard used to disable the
symbol and timeframe selectors whenever the market was closed, while its own
banner told the user to "Use Replay or CSV/local data" — disabling the controls
that Replay requires. Replay reads local parquet from cache/replay/ and needs no
live market, so selecting a symbol must remain possible when the market is shut.

Also protects the removal in bd ReEquity-pfw. A second guard,
services/watch/live_replay_guard_callbacks.py, owned the ``disabled`` property
of the three replay date-range controls and would have re-created the xi0
defect on a wider surface. It never actually fired, because it imported
``get_live_trading_day_status`` from services.market_calendar.live_trading_day
— a name that module has never defined — so its own except branch set the
function to None and the guard failed open on every request. Repairing that
import would have ACTIVATED the gating rather than fixed it. The module was
deleted; the tests at the bottom of this file keep it from coming back.
"""
from __future__ import annotations

from datetime import date
from pathlib import Path

import pytest
from dash import Dash
from deleted_code import importable_code_remains

from services.market_calendar import live_trading_day
from services.market_calendar.live_trading_day import (
    get_watch_live_trading_day_status,
)
from services.watch.live_guard_callbacks import (
    _build_guard_banner,
    register_watch_live_guard_callbacks,
)

# The three Replay date-range controls. Nothing may own their ``disabled``
# property: ui/tabs_ui.py declares them without it, so Dash defaults them to
# enabled, and a callback is the only way they can become disabled.
REPLAY_RANGE_CONTROLS = ("replay-date", "replay-end-date", "replay-load-range")

SATURDAY = date(2026, 11, 28)
WEEKDAY = date(2026, 11, 24)  # Tuesday


def _guard_callback(app: Dash):
    """Return the single callback registered by the live guard."""
    matches = [
        spec
        for key, spec in app.callback_map.items()
        if "watch-live-guard-banner" in key
    ]
    assert len(matches) == 1, f"expected exactly one live-guard callback, got {len(matches)}"
    return matches[0]


def _output_ids(app: Dash) -> set[str]:
    """Component.prop ids this guard writes to.

    Dash joins multi-output keys with '...', so splitting on '..' leaves a
    leading '.' on every element after the first. Stripping only whitespace
    makes every startswith() check below silently false — i.e. a vacuous test.
    Strip dots.
    """
    ids = set()
    for key in app.callback_map:
        if "watch-live-guard-banner" not in key:
            continue
        for part in key.split(".."):
            part = part.strip().strip(".")
            if part:
                ids.add(part)
    return ids


def test_calendar_still_reports_the_market_closed_on_a_weekend():
    """The calendar itself is correct and must keep working — we are not
    weakening the market-closed detection, only what it is applied to."""
    status = get_watch_live_trading_day_status(SATURDAY)
    assert status.allowed is False
    assert "weekend" in status.reason.lower()

    open_status = get_watch_live_trading_day_status(WEEKDAY)
    assert open_status.allowed is True


def test_guard_does_not_disable_the_symbol_selector():
    """The regression that would have caught bd ReEquity-xi0.

    Replay needs the symbol selector. The live-market guard must not own the
    ``disabled`` property of either selector.
    """
    app = Dash(__name__, suppress_callback_exceptions=True)
    register_watch_live_guard_callbacks(app)

    outputs = _output_ids(app)
    offenders = {
        o
        for o in outputs
        if o.startswith(("watch-symbol-dropdown", "watch-timeframe-dropdown"))
        and o.endswith(".disabled")
    }
    assert not offenders, (
        "the live-market guard must not disable the symbol/timeframe selectors "
        f"— Replay depends on them; found {sorted(offenders)}"
    )


def test_guard_still_warns_when_the_market_is_closed():
    """Removing the disabling must not remove the advisory banner."""
    app = Dash(__name__, suppress_callback_exceptions=True)
    register_watch_live_guard_callbacks(app)

    _guard_callback(app)  # still exactly one guard callback registered

    closed = _build_guard_banner(get_watch_live_trading_day_status(SATURDAY))
    text = str(closed).lower()

    assert "replay" in text, (
        f"expected the closed-market banner to still point at Replay; got {closed!r}"
    )


# --- bd ReEquity-pfw: the deleted second guard must not come back -----------


def test_the_calendar_never_exported_the_name_the_deleted_guard_imported():
    """Why the guard was dead rather than merely wrong.

    If someone ever ADDS this name to the calendar, the import in any resurrected
    copy of live_replay_guard_callbacks.py starts succeeding and the gating goes
    live silently. This asserts the name's absence so that becomes a deliberate
    act with a failing test attached, not an accident.
    """
    assert not hasattr(live_trading_day, "get_live_trading_day_status"), (
        "services.market_calendar.live_trading_day now exports "
        "get_live_trading_day_status. The replay guard deleted in bd "
        "ReEquity-pfw imported exactly this name and failed open because it was "
        "missing. Adding it can silently activate replay-control gating. The "
        "supported name is get_watch_live_trading_day_status."
    )


def test_the_deleted_replay_guard_module_is_gone():
    assert not importable_code_remains(
        "services.watch.live_replay_guard_callbacks"
    ), (
        "services/watch/live_replay_guard_callbacks.py is back. It was deleted "
        "in bd ReEquity-pfw: it gated the Replay date controls off the market "
        "calendar, which is the bd ReEquity-xi0 defect. A real Live/Replay "
        "toggle must key off explicit UI state instead."
    )


def test_app_py_does_not_register_a_replay_guard_subsystem():
    """The registration block, not just the module, has to stay deleted.

    Read as source rather than via the imported app, because a registration
    wrapped in STARTUP_HEALTH.guard() swallows its own ImportError and prints a
    single line — so a re-added broken block leaves no trace in app state.
    """
    app_py = Path(__file__).resolve().parents[1] / "Live" / "app.py"
    source = app_py.read_text(encoding="utf-8")
    offending = [
        line.strip()
        for line in source.splitlines()
        if "live_replay_guard" in line and not line.lstrip().startswith("#")
    ]
    assert not offending, (
        f"Live/app.py registers the replay guard again: {offending}"
    )


def test_no_callback_disables_the_replay_date_range_controls(app_module):
    """The behavioural guard, and the one that actually fails on a regression.

    Inspects the booted app's real callback_map, so it catches the gating no
    matter which module introduces it.
    """
    callback_map = getattr(app_module.app, "callback_map", {}) or {}
    assert callback_map, "no callbacks registered at all — registration failed"

    offenders = set()
    for key in callback_map:
        for part in key.split(".."):
            part = part.strip().strip(".")
            if not part.endswith(".disabled"):
                continue
            if part.rsplit(".", 1)[0] in REPLAY_RANGE_CONTROLS:
                offenders.add(part)

    assert not offenders, (
        "something now owns the 'disabled' property of the Replay date-range "
        f"controls: {sorted(offenders)}. Replay reads local data and needs no "
        "live market, so these must stay usable when the market is closed "
        "(bd ReEquity-pfw, bd ReEquity-xi0)."
    )
