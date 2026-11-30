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

# Tab values currently expected in Live/app.py's dcc.Tabs, in declaration order.
# NOTE the stale values: "Newsroom" has value "quotes" and "Settings" has value
# "charts", because the labels were renamed and the values never were
# (bd ReEquity-3d0.4). When that bead lands, update this list deliberately.
EXPECTED_TABS = {
    "dashboard": "Dashboard",
    "watch": "Watch",
    "quotes": "Newsroom",
    "auto-lab": "AI Auto Lab",
    "charts": "Settings",
    "data-library": "Data Library",
    "quant-dashboard": "Quant Dashboard",
}

# Callbacks registered against components that are NOT in the layout can never
# fire, and suppress_callback_exceptions=True hides that completely at runtime.
#
# This set is EMPTY and must stay empty. It began as a 19-id ratchet:
#   - 7 ids (charts-*, quotes-*) were leftovers from a Charts tab replaced by
#     Settings and a Quotes tab replaced by Newsroom; their callbacks were
#     deleted from Live/callbacks.py.
#   - 12 ids (autolab-*) were the Research Autolab panel, stripped from the
#     rendered tree by an import-time monkey-patch in ui/newsroom_ui.py while
#     its callbacks stayed wired. The owner chose to RESTORE the panel, so the
#     monkey-patch was deleted and the panel renders normally.
# Both groups are resolved (bd ReEquity-0ih.8).
#
# If a change makes this test fail, fix the wiring — do not add ids here.
KNOWN_ORPHANS: set[str] = set()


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
            "Data Library and Quant Dashboard are runtime-injected and fail "
            "SILENTLY to a bottom-of-page panel — check the startup output."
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

    def test_callback_targets_exist_in_layout(self, app_module):
        """Every callback output/input/state must resolve to a real component.

        suppress_callback_exceptions=True hides these at runtime, so a callback
        wired to an id that is not in the layout fails silently forever. This is
        exactly the defect shape found in the dead quant_dashboard modules,
        which target `quant-dashboard-refresh` while the live tab renders
        `quant-dashboard-native-refresh`.

        Uses Dash's structured callback_map entries (Output objects and
        input/state dicts) rather than parsing the mangled callback key string.
        Pattern-matching (dict) ids are skipped — they resolve dynamically.

        KNOWN_ORPHANS below is a RATCHET, not an excuse: these 3 groups of
        already-broken wiring are enumerated explicitly with their bead id so
        that any NEW orphan fails this test. Do not add to this list to make a
        change pass — shrink it. See bd ReEquity-0ih.8.
        """
        ids = set(_ids(app_module.app.layout))
        callback_map = getattr(app_module.app, "callback_map", {}) or {}
        assert callback_map, "no callbacks registered at all — registration failed"

        missing: dict[str, set[str]] = {"output": set(), "input": set(), "state": set()}

        for entry in callback_map.values():
            # `output` is a bare Output for single-output callbacks and a list
            # for multi-output ones. Normalise before iterating.
            outputs = entry.get("output")
            if outputs is None:
                outputs = []
            elif not isinstance(outputs, (list, tuple)):
                outputs = [outputs]

            for out in outputs:
                cid = getattr(out, "component_id", None)
                if isinstance(cid, str) and cid not in ids:
                    missing["output"].add(cid)
            for key, bucket in (("inputs", "input"), ("state", "state")):
                for dep in entry.get(key) or []:
                    cid = dep.get("id") if isinstance(dep, dict) else None
                    if isinstance(cid, str) and cid not in ids:
                        missing[bucket].add(cid)

        new_orphans = {
            kind: sorted(cids - KNOWN_ORPHANS)
            for kind, cids in missing.items()
            if cids - KNOWN_ORPHANS
        }
        assert not new_orphans, (
            "NEW callbacks reference component ids absent from the layout: "
            f"{new_orphans}. Either add the component to the layout or do not "
            "register the callback. Do not add these to KNOWN_ORPHANS."
        )

    def test_known_orphans_are_still_orphaned(self, app_module):
        """Fails when a KNOWN_ORPHANS entry gets fixed, so the list shrinks.

        Without this, the ratchet above rots: a repaired id would sit in
        KNOWN_ORPHANS forever, silently excusing itself and any future
        regression that reuses the same id.
        """
        ids = set(_ids(app_module.app.layout))
        resolved = sorted(KNOWN_ORPHANS & ids)
        assert not resolved, (
            f"these ids are no longer orphaned: {resolved}. Remove them from "
            "KNOWN_ORPHANS in this file (bd ReEquity-0ih.8)."
        )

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
        "RESEARCH AUTOLAB",
        "AI AUTO LAB",
        "DATA LIBRARY",
        "QUANT DASHBOARD",
        "RESEARCH LOOP CONTROLS",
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
