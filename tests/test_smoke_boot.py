"""Boot smoke test — wiring integrity of the Dash application.

This is the highest-value test in the project. It catches the whole class of
defect this codebase is prone to, where a subsystem fails to attach and the app
still "works":

- a tab that silently detached, because Data Library and Quant Dashboard are
  grafted onto app.layout at import time by tree-walking code that identifies
  the Tabs component by its lowercased class name, and FALLS BACK to rendering
  the panel at the bottom of the page instead of erroring
- the same tab wired twice (Live/app.py contains two full Data Library
  integration blocks plus two monkey-patch layers)
- a dead tab hidden behind a `try/except` that prints one console line
- a callback referencing a component id that is not in the layout, which
  `suppress_callback_exceptions=True` makes invisible at runtime

Importing Live/app.py has real side effects (it builds the app, registers every
subsystem, and constructs RealTimeIB), so the module is imported ONCE per
session and inspected, never re-imported per test.

No network: the market-data provider is forced to the CSV path via
MARKET_DATA_PROVIDER so IBKR autostart is skipped.
"""
from __future__ import annotations

import os
from collections import Counter

import pytest

pytestmark = pytest.mark.smoke

# Tab values expected in Live/app.py's dcc.Tabs. Each value is the slug of its
# label. Updated deliberately by bd ReEquity-3d0.4 (Newsroom was "quotes",
# Settings was "charts") and bd ReEquity-zna.3 (the "Quant Dashboard" tab is
# now "Experiments", the name decided in bd ReEquity-zna.1). "data-library" was
# removed deliberately by bd ReEquity-3d0.6: the Data Library was merged into
# the Experiments tab as its "All artifacts" view (absence is pinned in
# tests/test_experiments_tab_and_theme_run_controls.py).
EXPECTED_TABS = {
    "dashboard": "Dashboard",
    "watch": "Watch",
    "newsroom": "Newsroom",
    "auto-lab": "AI Auto Lab",
    "settings": "Settings",
    "experiments": "Experiments",
}

@pytest.fixture(scope="module")
def app_module(app_module):
    """Pass through the session-scoped ``app_module`` fixture in tests/conftest.py.

    Not a second import, deliberately: importing ``Live/app.py`` registers every
    subsystem into the module-level ``STARTUP_HEALTH`` singleton, so a second
    import path would make duplicate-registration assertions depend on test
    ordering. Overriding the name here keeps this file's test signatures
    unchanged while there is exactly one imported copy suite-wide.
    """
    return app_module


def _walk(component):
    """Yield every component in a Dash layout tree, depth-first."""
    stack = [component]
    while stack:
        item = stack.pop()
        if item is None or isinstance(item, (str, int, float, bool)):
            continue
        if isinstance(item, (list, tuple)):
            stack.extend(item)
            continue
        yield item
        children = getattr(item, "children", None)
        if isinstance(children, (list, tuple)):
            stack.extend(children)
        elif children is not None:
            stack.append(children)


def _ids(layout):
    return [
        cid for cid in (getattr(c, "id", None) for c in _walk(layout))
        if isinstance(cid, str)
    ]


def _tabs(layout):
    out = {}
    for c in _walk(layout):
        if type(c).__name__ == "Tab":
            value = getattr(c, "value", None)
            if isinstance(value, str):
                out[value] = getattr(c, "label", None)
    return out


class TestAppBoots:
    def test_app_object_exists(self, app_module):
        assert getattr(app_module, "app", None) is not None
        assert getattr(app_module.app, "layout", None) is not None

    def test_title_is_set(self, app_module):
        """Guards the rebrand: APP_TITLE drives the browser tab title."""
        assert isinstance(app_module.app.title, str)
        assert app_module.app.title.strip() != ""


class TestTabWiring:
    def test_all_expected_tabs_present(self, app_module):
        """THE regression guard for silent tab detachment."""
        found = _tabs(app_module.app.layout)
        missing = sorted(set(EXPECTED_TABS) - set(found))
        assert not missing, (
            f"tabs missing from the layout: {missing}. "
            "Every tab is declared in Live/app.py; check the startup output."
        )

    def test_tab_labels_match(self, app_module):
        found = _tabs(app_module.app.layout)
        wrong = {
            v: (found.get(v), label)
            for v, label in EXPECTED_TABS.items()
            if v in found and found[v] != label
        }
        assert not wrong, f"tab label changed (value: (actual, expected)): {wrong}"

    def test_no_runtime_fallback_panels(self, app_module):
        """The injection fallbacks render these ids instead of a real tab."""
        ids = set(_ids(app_module.app.layout))
        fallbacks = {
            "data-library-tab-fallback",
            "data-library-runtime-fallback-section",
        }
        hit = sorted(fallbacks & ids)
        assert not hit, (
            f"runtime fallback panel(s) present: {hit} — tab attachment failed "
            "and the panel was appended to the page instead."
        )


class TestLayoutIntegrity:
    def test_no_duplicate_component_ids(self, app_module):
        """Catches a subsystem wired twice.

        Live/app.py contains two full Data Library integration blocks; they are
        idempotent only because each detects 'data-library-root' first. If that
        guard ever breaks, this test fails instead of the browser behaving oddly.
        """
        counts = Counter(_ids(app_module.app.layout))
        dupes = {cid: n for cid, n in counts.items() if n > 1}
        assert not dupes, f"duplicate component ids in layout: {dupes}"

    def test_core_shell_ids_present(self, app_module):
        """The persistent shell and the intervals the whole UI depends on."""
        ids = set(_ids(app_module.app.layout))
        required = {
            "main-tabs",        # the Tabs container the injection code searches for
            "pair-title",
            "quote-strip",
            "ui-interval",      # 500 ms general refresh
            "replay-clock",     # 250 ms replay heartbeat
        }
        missing = sorted(required - ids)
        assert not missing, f"core shell ids missing: {missing}"

    # MOVED (bd ReEquity-3dy): test_callback_targets_exist_in_layout and
    # test_known_orphans_are_still_orphaned, with their empty KNOWN_ORPHANS
    # ratchet, now live in tests/test_layout_ids_match_callback_ids.py, which
    # holds the id contract in BOTH directions. Two tests for one concept is a
    # bug here (AGENTS.md rule 6), and this copy was wrong on pattern-matching
    # ids: Dash stores a wildcard Input/State id as a JSON string, which this
    # test compared as a plain id and would have reported as missing, while it
    # silently skipped dict Output ids and walked only `children`.

    def test_callback_count_is_plausible(self, app_module):
        """A floor on registration, so a swallowed exception cannot pass silently.

        Every subsystem registers inside a try/except that prints one line, so
        if (say) the Newsroom registration starts throwing, the app still boots
        with far fewer callbacks. 60 were registered when this test was written;
        the floor is deliberately loose to allow refactoring but tight enough to
        catch a whole subsystem dropping out.
        """
        count = len(getattr(app_module.app, "callback_map", {}) or {})
        assert count >= 50, (
            f"only {count} callbacks registered (expected >= 50). A subsystem "
            "probably failed to register — read the startup console output."
        )

# ---------------------------------------------------------------------------
# Startup health report (bd ReEquity-37j.3)
# ---------------------------------------------------------------------------


def test_every_subsystem_registered_at_startup(app_module):
    """The health report must show a fully-registered app.

    This is the assertion that turns "the app booted" into "the app booted
    WITH all its subsystems". Before the health collector existed, a dead tab
    was one console line among many and nothing failed.

    If this test fails, read the failing subsystem's detail and fix the wiring.
    Do NOT relax the assertion — a silently dead tab is the exact defect this
    whole file exists to catch.
    """
    health = app_module.STARTUP_HEALTH
    payload = health.to_dict()

    assert payload["subsystems"], (
        "no subsystem outcomes were recorded; the health collector is no longer "
        "wired into Live/app.py startup"
    )
    assert not health.failures, (
        "subsystems failed to register at startup:\n  "
        + "\n  ".join(f"{r.name}: {r.error_type}: {r.detail}" for r in health.failures)
    )


def test_startup_health_covers_the_known_subsystems(app_module):
    """Guards against the collector silently losing coverage.

    A refactor that dropped a guard() call would leave this app looking
    healthy while reporting on fewer subsystems than it has.
    """
    recorded = {r.name for r in app_module.STARTUP_HEALTH.subsystems}

    expected = {
        "ENV (.env load)",
        "AI ADVISOR",
        "STRATEGY AI CONTEXT",
        "NEWSROOM",
        "WATCH LIVE GUARD",
        # "WATCH LIVE/REPLAY GUARD" removed 2026-11-30 (bd ReEquity-pfw): the
        # subsystem it named was deleted, not merely unregistered. See
        # tests/test_watch_replay_controls.py for the guards that keep it gone.
        "RESEARCH ANALYST",
        # "RESEARCH AUTOLAB" renamed to "MACRO OVERLAY" (bd ReEquity-1lg): the
        # guard is the same registration, under the feature's real name. Still 13.
        "MACRO OVERLAY",
        "AI AUTO LAB",
        # "DATA LIBRARY" and "QUANT DASHBOARD" merged into one "EXPERIMENTS"
        # guard with the tabs themselves (bd ReEquity-3d0.6): boot reports
        # 13 of 13, not 14.
        "EXPERIMENTS",
        # "RESEARCH LOOP CONTROLS" removed deliberately (bd ReEquity-3d0.7): the
        # Research Loop was folded into Auto Lab as its Theme run mode, which
        # registers inside "AI AUTO LAB". Boot then reported 14 of 14, not 15.
        "LEAVE GUARD",
        # Added by bd ReEquity-ffe: the Settings health panel's own callback.
        # Boot now reports 14 of 14.
        "SUBSYSTEM HEALTH",
        # Added by bd ReEquity-bhp: the first-run / Settings setup keys form.
        # Boot now reports 15 of 15.
        "SETUP KEYS",
    }

    missing = expected - recorded
    assert not missing, f"these subsystems are no longer health-checked: {sorted(missing)}"


# REMOVED 2026-11-28: test_data_library_double_wiring_is_reported_not_hidden.
#
# It was a deliberate ratchet asserting STARTUP_HEALTH.duplicates ==
# ["DATA LIBRARY"], to keep the known double-wiring visible, and its own
# docstring said to DELETE it rather than relax it once bd ReEquity-68o.5
# landed. The post-__main__-guard Data Library block is gone, so the duplicate
# list is empty and the invariant moved to where it belongs:
#
#   tests/test_app_main_guard_is_last.py
#     ::TestImportWiresEachSubsystemOnce::test_no_subsystem_registers_twice_on_import
#
# Re-asserting it here as well would be two tests for one concept.
