"""Startup health: make a half-broken app look half-broken.

bd ReEquity-37j.3. Live/app.py registers ~13 subsystems inside bare
``try/except`` blocks that print one line and continue. That property is
DELIBERATE and must survive — the app should always boot. The defect is the
signal, not the suppression:

  * Successes print NOTHING, so "11 of 13 registered" is indistinguishable
    from "8 of 13" unless you know every subsystem name by heart.
  * The six existing failure messages use six different formats
    ("[AI ADVISOR] callback registration skipped", "[WARN] AI Auto Lab
    callbacks not registered", "v23.4.1 Data Library Runtime Wiring Fix
    failed", "[v24.8.3 native quant dashboard tab] disabled", ...), so they
    cannot be grepped or counted as a class.
  * Combined with ``suppress_callback_exceptions=True`` and the Data Library's
    append-to-bottom-of-page fallback, a substantially broken app presents as
    a working one.

So this module collects registration OUTCOMES — successes included — and can
state the total. It is deliberately dash-free so ``app.py`` can import it as
its first act and so these tests stay cheap.

It must never change whether the app boots: ``guard()`` swallows exactly what
the bare ``except Exception`` swallowed before.
"""
from __future__ import annotations

import pytest

from services.platform_health.startup_health import STATUS_REGISTERED, StartupHealth


def test_guard_records_a_success():
    health = StartupHealth()

    with health.guard("NEWSROOM"):
        pass

    assert health.counts == {"registered": 1, "failed": 0, "degraded": 0}
    assert health.ok


def test_guard_swallows_the_failure_so_the_app_still_boots():
    """The whole point of the existing try/except. Do not regress it."""
    health = StartupHealth()

    # No pytest.raises here: an escaping exception would stop app.py dead,
    # which is the behaviour this project relies on NOT happening.
    with health.guard("NEWSROOM"):
        raise RuntimeError("boom")

    assert health.counts["failed"] == 1
    assert not health.ok


def test_failure_captures_the_type_and_message():
    health = StartupHealth()

    with health.guard("AUTO LAB"):
        raise ImportError("no module named widgets")

    record = health.find("AUTO LAB")
    assert record is not None
    assert record.status == "failed"
    assert record.error_type == "ImportError"
    assert "no module named widgets" in record.detail


def test_summary_counts_and_names_the_failures():
    health = StartupHealth()
    with health.guard("NEWSROOM"):
        pass
    with health.guard("AUTO LAB"):
        raise RuntimeError("boom")
    with health.guard("QUANT DASHBOARD"):
        raise ValueError("nope")

    line = health.summary_line()

    assert "1 of 3" in line
    assert "AUTO LAB" in line and "QUANT DASHBOARD" in line
    assert "NEWSROOM" not in line, "the summary should name failures, not successes"


def test_summary_is_unambiguous_when_everything_works():
    health = StartupHealth()
    for name in ("A", "B", "C"):
        with health.guard(name):
            pass

    line = health.summary_line()

    assert "3 of 3" in line
    assert health.ok
    # A reader must be able to tell "all good" from "nothing registered at all".
    assert "0 of 0" not in line


def test_an_empty_report_is_not_reported_as_healthy():
    """Zero subsystems means the collector was never wired, not success."""
    health = StartupHealth()

    assert not health.ok
    assert "no subsystems" in health.summary_line().lower()


def test_duplicate_registration_is_flagged():
    """Surfaces the double-wiring defect rather than hiding it.

    app.py wires the Data Library TWICE (bd ReEquity-68o.3: a v23.4.1 block and
    a v23.4 block, plus two more monkey-patch layers). Both are idempotent in
    practice, so nothing errors and nothing reports it. A health collector that
    silently accepted the second registration would make that invisible too.
    """
    health = StartupHealth()
    with health.guard("DATA LIBRARY"):
        pass
    with health.guard("DATA LIBRARY"):
        pass

    assert health.duplicates == ["DATA LIBRARY"]
    assert "duplicate" in health.summary_line().lower()


def test_duplicate_detection_also_covers_record():
    """record() must detect duplicates too, not just guard().

    This gap was real: app.py's two Data Library blocks both report via
    record() (they are large pre-existing try/except blocks that were not
    converted to guard()), so a guard-only check reported "13 of 13
    registered" for the very double-wiring it was built to expose.
    """
    health = StartupHealth()
    health.record("DATA LIBRARY", STATUS_REGISTERED, "v23.4.1 block")
    health.record("DATA LIBRARY", STATUS_REGISTERED, "v23.4 trailing block")

    assert health.duplicates == ["DATA LIBRARY"]
    assert "duplicate" in health.summary_line().lower()


def test_duplicate_detection_is_mixed_mode():
    """One site using guard() and another using record() still counts."""
    health = StartupHealth()
    with health.guard("DATA LIBRARY"):
        pass
    health.record("DATA LIBRARY", STATUS_REGISTERED, "second wiring")

    assert health.duplicates == ["DATA LIBRARY"]


def test_degraded_is_distinct_from_failed():
    """A subsystem can register and still be partly unavailable."""
    health = StartupHealth()
    with health.guard("RESEARCH LOOP"):
        health.degrade("RESEARCH LOOP", "no bars data; real evaluation unavailable")

    record = health.find("RESEARCH LOOP")
    assert record is not None
    assert record.status == "degraded"
    assert health.counts["degraded"] == 1
    assert not health.ok


def test_report_lines_are_stable_and_greppable():
    """One format, one prefix — so failures can be counted as a class."""
    health = StartupHealth()
    with health.guard("NEWSROOM"):
        pass
    with health.guard("AUTO LAB"):
        raise RuntimeError("boom")

    lines = health.report_lines()

    assert all(line.startswith("[HEALTH]") for line in lines), lines
    assert any("NEWSROOM" in line and "registered" in line for line in lines)
    assert any("AUTO LAB" in line and "FAILED" in line for line in lines)


def test_to_dict_is_json_serialisable_for_the_ui():
    import json

    health = StartupHealth()
    with health.guard("NEWSROOM"):
        pass
    with health.guard("AUTO LAB"):
        raise RuntimeError("boom")

    payload = health.to_dict()

    json.dumps(payload)  # must not raise
    assert payload["counts"]["registered"] == 1
    assert payload["ok"] is False
    assert len(payload["subsystems"]) == 2


def test_guard_returns_control_so_callers_can_record_detail():
    """The guard yields the record, so a site can annotate what it wired."""
    health = StartupHealth()

    with health.guard("NEWSROOM") as record:
        record.detail = "12 callbacks"

    found = health.find("NEWSROOM")
    assert found is not None
    assert found.detail == "12 callbacks"


def test_keyboard_interrupt_is_not_swallowed():
    """Only Exception is caught, matching the original blocks.

    Swallowing BaseException would make Ctrl-C during startup impossible to
    act on, and would hide SystemExit.
    """
    health = StartupHealth()

    with pytest.raises(KeyboardInterrupt):
        with health.guard("NEWSROOM"):
            raise KeyboardInterrupt

    assert health.counts["failed"] == 0
