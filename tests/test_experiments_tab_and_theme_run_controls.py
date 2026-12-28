"""Experiments tab and the Auto Lab Theme run controls - behavioural wiring tests.

These replaced three version-stamped self-tests that asserted on the SOURCE
TEXT of Live/app.py (AGENTS.md rules 3 and 5 forbid both the naming and the
technique): the old Quant Dashboard's self_test_v24_8_3.py and the Research
Loop's self_test_v24_9_1.py / self_test_v24_9_4.py.

The Research Loop panel those covered was folded into Auto Lab as its Theme run
mode (bd ReEquity-3d0.7, owner decision option b). The Experiments tab is now a
read-only results browser, and the run controls live on the AI Auto Lab tab.
Every assertion is on the rendered component tree, the registered callback map
or an importable object.
"""

from __future__ import annotations

import inspect
import os

import pytest

pytestmark = pytest.mark.smoke


@pytest.fixture(scope="module")
def app_module():
    """Import Live/app.py once with IBKR autostart disabled."""
    os.environ.setdefault("MARKET_DATA_PROVIDER", "csv")
    try:
        import app as app_module  # noqa: PLC0415  (Live/ is on sys.path via pyproject)
    except Exception as exc:  # pragma: no cover - this IS the failure we report
        pytest.fail(f"Live/app.py failed to import: {type(exc).__name__}: {exc}")
    return app_module


def _walk(component):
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


def _by_id(layout, target):
    for component in _walk(layout):
        if getattr(component, "id", None) == target:
            return component
    return None


def _ids(layout):
    return {cid for cid in (getattr(c, "id", None) for c in _walk(layout)) if isinstance(cid, str)}


def _tab(layout, value):
    for component in _walk(layout):
        if type(component).__name__ == "Tab" and getattr(component, "value", None) == value:
            return component
    return None


def _callback_for_input(app_module, component_id):
    for entry in (getattr(app_module.app, "callback_map", {}) or {}).values():
        if any(
            isinstance(dep, dict) and dep.get("id") == component_id
            for dep in entry.get("inputs") or []
        ):
            return entry
    return None


THEME_CONTROLS = {
    "main-autolab-run-theme",
    "main-autolab-theme-input",
    "main-autolab-theme-max-candidates",
    "main-autolab-theme-status",
    "main-autolab-theme-report",
}


class TestExperimentsTab:
    """Replaces self_test_v24_8_3.py."""

    def test_native_tab_exists(self, app_module):
        tab = _tab(app_module.app.layout, "experiments")
        assert tab is not None, "no Tab with value 'experiments' in the layout"
        # Was "Quant Dashboard"; renamed deliberately by bd ReEquity-zna.3.
        assert getattr(tab, "label", None) == "Experiments"

    def test_native_tab_does_not_use_an_iframe(self, app_module):
        """The v24.8.1 integration embedded a standalone app on port 8061."""
        tab = _tab(app_module.app.layout, "experiments")
        assert tab is not None
        iframes = [c for c in _walk(tab) if type(c).__name__ == "Iframe"]
        assert not iframes, "the Experiments tab renders an Iframe; it must render natively"

    def test_native_controls_are_present(self, app_module):
        ids = _ids(app_module.app.layout)
        missing = sorted({"experiments-refresh", "experiments-row-limit"} - ids)
        assert not missing, f"native Experiments controls missing: {missing}"

    def test_the_data_library_tab_is_gone(self, app_module):
        """bd ReEquity-3d0.6: merged into Experiments, not left beside it (rule 6)."""
        assert _tab(app_module.app.layout, "data-library") is None
        experiments = _tab(app_module.app.layout, "experiments")
        # Its catalog browser now lives INSIDE the Experiments tab.
        assert {"data-library-artifact-select", "data-library-preview"} <= _ids(experiments)

    def test_settings_tab_is_last(self, app_module):
        """Read the order off the Tabs container's children: _walk() is a
        stack DFS and yields siblings in REVERSE order."""
        tabs = _by_id(app_module.app.layout, "main-tabs")
        assert tabs is not None, "main-tabs container not in layout"
        children = tabs.children if isinstance(tabs.children, (list, tuple)) else [tabs.children]
        values = [
            v
            for v in (getattr(c, "value", None) for c in children if type(c).__name__ == "Tab")
            if isinstance(v, str)
        ]
        assert values, "no tabs found in the main-tabs container"
        assert values[-1] == "settings", f"Settings is no longer the last tab; order is {values}"

    def test_experiments_is_a_read_only_browser(self, app_module):
        """bd ReEquity-3d0.7: no run controls on Experiments, Theme or otherwise."""
        tab = _tab(app_module.app.layout, "experiments")
        assert tab is not None
        ids = _ids(tab)
        assert not ids & THEME_CONTROLS
        assert not any(cid.startswith("research-loop-") for cid in ids), sorted(ids)

    def test_no_callback_cross_triggers_the_experiments_refresh(self, app_module):
        """The Research Loop run bumped the refresh button's n_clicks to force a
        reload - a cross-feature trigger deleted with it."""
        for entry in (getattr(app_module.app, "callback_map", {}) or {}).values():
            outputs = entry.get("output") or ""
            assert "experiments-refresh.n_clicks" not in str(outputs), entry


class TestThemeRunControls:
    """Replaces the Research Loop control tests (self_test_v24_9_1/_9_4)."""

    def test_controls_are_on_the_auto_lab_tab(self, app_module):
        """Containment, not mere presence."""
        tab = _tab(app_module.app.layout, "auto-lab")
        assert tab is not None, "no Tab with value 'auto-lab' in the layout"
        missing = sorted(THEME_CONTROLS - _ids(tab))
        assert not missing, f"Theme run controls missing from the AI Auto Lab tab: {missing}"

    def test_run_button_is_wired_to_a_callback(self, app_module):
        assert _callback_for_input(app_module, "main-autolab-run-theme") is not None, (
            "no callback takes main-autolab-run-theme as an Input"
        )

    def test_the_run_reads_every_control_it_depends_on(self, app_module):
        """Controls must not be decorative (the shape of bd ReEquity-7ti.3).

        The Research Loop's evaluation-mode dropdown once existed while the
        callback never read it. The Theme run's theme, candidate count, the
        shared symbol list and the Auto Lab capital assumptions must all be
        State of the run callback.
        """
        entry = _callback_for_input(app_module, "main-autolab-run-theme")
        assert entry is not None
        state_ids = {dep.get("id") for dep in entry.get("state") or [] if isinstance(dep, dict)}
        required = {
            "main-autolab-theme-input",
            "main-autolab-theme-max-candidates",
            "main-autolab-symbols",
            "main-autolab-capital-store",
        }
        missing = sorted(required - state_ids)
        assert not missing, f"the Theme run callback ignores {missing}"

    def test_the_research_loop_is_gone(self):
        """Rule 6: the loser is deleted, not left beside the Theme run."""
        from deleted_code import importable_code_remains

        assert not importable_code_remains("services.research_loop")


class TestTabsAreDeclaredNotInjected:
    """The screens must be ordinary layout children, not grafts.

    Until bd ReEquity-3d0.1 these screens were built by generated blocks at
    the bottom of Live/app.py that attached themselves by walking app.layout,
    tolerated a miss by printing one line, and still recorded
    STATUS_REGISTERED - so the health report read green with the UI absent.
    """

    def test_experiments_tab_is_a_direct_child_of_the_tabs_container(self, app_module):
        tabs = _by_id(app_module.app.layout, "main-tabs")
        assert tabs is not None, "main-tabs container not in layout"
        children = tabs.children if isinstance(tabs.children, (list, tuple)) else [tabs.children]
        values = [getattr(c, "value", None) for c in children]
        assert "experiments" in values, (
            f"Experiments is not a declared child of main-tabs: {values}"
        )
        assert "auto-lab" in values, f"AI Auto Lab is not a declared child of main-tabs: {values}"

    def test_no_injection_machinery_survives_in_the_app_module(self, app_module):
        """AGENTS.md rule 2: no version-prefixed identifiers."""
        leaked = sorted(
            name
            for name in vars(app_module)
            if name.startswith(("_v23_4_", "_v24_8_3_", "_v24_9_1_"))
        )
        assert not leaked, f"version-prefixed identifiers back in Live/app.py: {leaked}"

    def test_the_layout_builders_work_on_their_own(self):
        """The builders must work without importing Live/app.py (bd ReEquity-68o.1)."""
        from services.experiments.ui import build_experiments_layout
        from ui.auto_lab_ui import build_auto_lab_tab

        page_ids = _ids(build_experiments_layout())
        # The three views of bd ReEquity-3d0.6 and the health panel.
        required = {
            "experiments-refresh",
            "experiments-row-limit",
            "experiments-repo-root",
            "experiments-status",
            "experiments-counts",
            "experiments-run-table",
            "experiments-run-select",
            "experiments-run-detail",
            "experiments-run-artifact-preview",
            "data-library-results-table",
            "data-library-preview",
        }
        missing = sorted(required - page_ids)
        assert not missing, f"build_experiments_layout is missing {missing}"
        assert THEME_CONTROLS <= _ids(build_auto_lab_tab())

    def test_the_experiments_page_takes_no_injected_panels(self):
        """``extra_panels`` existed only to carry the Research Loop panel in; it
        was deleted with it so nothing can be spliced into the page again."""
        from services.experiments.ui import build_experiments_layout

        assert not inspect.signature(build_experiments_layout).parameters


class TestStylesheet:
    """Verify the consolidated main-tab styles are served by Dash."""

    def test_main_tab_stylesheet_is_served_and_linked(self, app_module):
        client = app_module.app.server.test_client()
        page = client.get("/")
        assert page.status_code == 200
        assert b"/assets/style.workstation.css" in page.data

        stylesheet = client.get("/assets/style.workstation.css")
        assert stylesheet.status_code == 200
        css = stylesheet.get_data(as_text=True)

        required = [
            ".main-tab",
            ".main-tab-selected",
            '[role="tab"]',
            ".quant-native-page",
            ".quant-native-controls",
            ".autolab-theme-table",
            ".autolab-theme-blocking-warning",
        ]
        missing = [cls for cls in required if cls not in css]
        assert not missing, f"main-tab styles missing from served stylesheet: {missing}"
        assert ".research-loop-" not in css, "styles for the deleted Research Loop panel remain"
