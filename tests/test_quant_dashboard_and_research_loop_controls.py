"""Quant Dashboard tab and Research Loop controls — behavioural wiring tests.

These replace three version-stamped self-tests that asserted on the SOURCE TEXT
of Live/app.py (AGENTS.md rules 3 and 5 forbid both the naming and the
technique):

    services/quant_dashboard/self_test_v24_8_3.py
    services/research_loop/self_test_v24_9_1.py
    services/research_loop/self_test_v24_9_4.py

All three located a ``# BEGIN v.. / # END v..`` banner pair in app.py by string
search and then grepped the slice between them. That is why they broke the
moment the banners were retired: they tested the comments, not the controls.
Two of them also made contradictory demands on the same banner — v24_9_1
asserted ``BEGIN v24.9.1`` was present exactly once while v24_9_4 asserted it
was absent, so they could never both pass.

Every assertion below is on the rendered component tree or an importable
object, so the banners are free to go and the panel is still protected. The
intent of the originals is preserved item for item; see each test's docstring.
"""
from __future__ import annotations

import os

import pytest

pytestmark = pytest.mark.smoke


@pytest.fixture(scope="module")
def app_module():
    """Import Live/app.py once with IBKR autostart disabled.

    Same approach as tests/test_smoke_boot.py; the import is cached by Python,
    so this does not pay the boot cost twice.
    """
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
    return {
        cid for cid in (getattr(c, "id", None) for c in _walk(layout))
        if isinstance(cid, str)
    }


def _quant_tab(layout):
    for component in _walk(layout):
        if type(component).__name__ == "Tab" and getattr(component, "value", None) == "experiments":
            return component
    return None


class TestQuantDashboardNativeTab:
    """Replaces self_test_v24_8_3.py."""

    def test_native_tab_exists(self, app_module):
        tab = _quant_tab(app_module.app.layout)
        assert tab is not None, "no Tab with value 'experiments' in the layout"
        # Was "Quant Dashboard"; renamed deliberately by bd ReEquity-zna.3.
        assert getattr(tab, "label", None) == "Experiments"

    def test_native_tab_does_not_use_an_iframe(self, app_module):
        """The v24.8.1 integration embedded a standalone app on port 8061 in an
        Iframe. The native tab must render in-process instead."""
        tab = _quant_tab(app_module.app.layout)
        assert tab is not None
        iframes = [c for c in _walk(tab) if type(c).__name__ == "Iframe"]
        assert not iframes, (
            "the Quant Dashboard tab renders an Iframe — the standalone-port "
            "integration is back; it must render natively"
        )

    def test_native_controls_are_present(self, app_module):
        """The refresh button and row limit the native tab is driven by.

        The single-option "SQLite" backend dropdown is gone (bd ReEquity-r8i);
        tests/test_no_database_backend_selector.py pins its absence.
        """
        ids = _ids(app_module.app.layout)
        required = {
            "quant-dashboard-native-refresh",
            "quant-dashboard-row-limit",
        }
        missing = sorted(required - ids)
        assert not missing, f"native Quant Dashboard controls missing: {missing}"

    def test_settings_tab_is_last(self, app_module):
        """The original asserted 'filtered_tabs.extend(settings_tabs)' appeared
        in the source. The behaviour that line implements is: Settings sorts to
        the end of the tab bar.

        NOTE: read the order off the Tabs container's children. _walk() is a
        stack-based DFS and yields siblings in REVERSE declaration order, which
        silently inverts any order assertion built on it.
        """
        tabs = _by_id(app_module.app.layout, "main-tabs")
        assert tabs is not None, "main-tabs container not in layout"

        children = tabs.children
        if not isinstance(children, (list, tuple)):
            children = [children]
        values = [
            getattr(c, "value", None)
            for c in children
            if type(c).__name__ == "Tab"
        ]
        values = [v for v in values if isinstance(v, str)]
        assert values, "no tabs found in the main-tabs container"
        # Was the stale value "charts" until bd ReEquity-3d0.4 renamed it.
        assert values[-1] == "settings", (
            f"Settings is no longer the last tab; order is {values}"
        )


class TestResearchLoopControls:
    """Replaces self_test_v24_9_1.py and self_test_v24_9_4.py."""

    def test_control_panel_and_inputs_exist(self, app_module):
        ids = _ids(app_module.app.layout)
        required = {
            "research-loop-controls-panel",
            "research-loop-run-button",
            "research-loop-theme",
            "research-loop-symbols",
            "research-loop-max-candidates",
            "research-loop-evaluation-mode",
        }
        missing = sorted(required - ids)
        assert not missing, f"Research Loop controls missing from the layout: {missing}"

    def test_evaluation_mode_offers_all_three_modes(self, app_module):
        """From self_test_v24_9_4: hybrid_safe / real_required / proxy.

        Asserted against the dropdown's actual options rather than the text of
        the file that builds it.
        """
        dropdown = _by_id(app_module.app.layout, "research-loop-evaluation-mode")
        assert dropdown is not None, "research-loop-evaluation-mode not in layout"

        options = getattr(dropdown, "options", None) or []
        values = {
            v for v in (
                (opt.get("value") if isinstance(opt, dict) else opt)
                for opt in options
            )
            if isinstance(v, str)
        }
        missing = {"hybrid_safe", "real_required", "proxy"} - values
        assert not missing, (
            f"evaluation-mode dropdown missing options {sorted(missing)}; has {sorted(values)}"
        )

    def test_research_loop_config_carries_evaluation_mode(self):
        """From self_test_v24_9_4: ResearchLoopConfig must expose the field the
        dropdown feeds, otherwise the control is decorative."""
        import dataclasses

        from services.research_loop.orchestrator import ResearchLoopConfig

        fields = {f.name for f in dataclasses.fields(ResearchLoopConfig)}
        assert "evaluation_mode" in fields, (
            f"ResearchLoopConfig has no evaluation_mode field; has {sorted(fields)}"
        )

    def test_evaluation_mode_is_passed_to_the_orchestrator(self, app_module):
        """The control must not be decorative.

        This is the shape of bd ReEquity-7ti.3: ResearchLoopConfig carried an
        evaluation_mode field and the CLI exposed --evaluation-mode, but the
        browser callback never read a control for it, so every UI run silently
        used the default. Assert the run callback actually takes the dropdown
        as State.
        """
        callback_map = getattr(app_module.app, "callback_map", {}) or {}
        wired = False
        for entry in callback_map.values():
            for dep in entry.get("state") or []:
                if isinstance(dep, dict) and dep.get("id") == "research-loop-evaluation-mode":
                    wired = True
        assert wired, (
            "no callback reads research-loop-evaluation-mode as State — the "
            "dropdown exists but cannot affect the run"
        )

    def test_run_button_is_wired_to_a_callback(self, app_module):
        """The original asserted the string 'run_research_loop' appeared in the
        block. The behaviour is: clicking Run triggers a registered callback."""
        callback_map = getattr(app_module.app, "callback_map", {}) or {}
        wired = any(
            "research-loop-run-button" in key
            or any(
                (dep.get("id") if isinstance(dep, dict) else None) == "research-loop-run-button"
                for dep in (entry.get("inputs") or [])
            )
            for key, entry in callback_map.items()
        )
        assert wired, "no callback takes research-loop-run-button as an Input"


class TestTabsAreDeclaredNotInjected:
    """The screens must be ordinary layout children, not grafts.

    Until bd ReEquity-3d0.1 both of these screens were built by generated
    blocks at the bottom of Live/app.py that attached themselves by walking
    app.layout at import time: the Quant Dashboard searched the tab list for
    Settings and inserted itself before it, and the Research Loop panel
    searched for a component whose className contained "quant-native-page" and
    spliced itself into that component's children at hardcoded index 2.

    Both tolerated a miss by printing a single console line - and both then
    recorded STATUS_REGISTERED anyway, so the startup health report read green
    while the UI was absent. The tests above would have caught a total failure,
    but not a return to the injection technique, which is what makes the
    failure silent. These do.
    """

    def test_quant_dashboard_tab_is_a_direct_child_of_the_tabs_container(self, app_module):
        tabs = _by_id(app_module.app.layout, "main-tabs")
        assert tabs is not None, "main-tabs container not in layout"
        children = tabs.children
        if not isinstance(children, (list, tuple)):
            children = [children]
        values = [getattr(c, "value", None) for c in children]
        assert "experiments" in values, (
            "the Quant Dashboard tab is not a declared child of main-tabs; it is "
            f"being attached some other way. Direct children: {values}"
        )

    def test_research_loop_panel_is_inside_the_quant_dashboard_tab(self, app_module):
        """Containment, not mere presence.

        The injected version could land anywhere - including the bottom of the
        page, which is what the Data Library graft's fallback did. Asserting
        only that the id exists somewhere in the layout would pass for a panel
        rendered outside the tab entirely.
        """
        tab = _quant_tab(app_module.app.layout)
        assert tab is not None, "no Tab with value 'experiments' in the layout"
        assert "research-loop-controls-panel" in _ids(tab), (
            "research-loop-controls-panel is not inside the Quant Dashboard tab"
        )

    def test_no_injection_machinery_survives_in_the_app_module(self, app_module):
        """AGENTS.md rule 2: no version-prefixed identifiers.

        These three families were the generated blocks. Any of them reappearing
        as a module attribute means a block was re-added rather than a module
        imported.
        """
        leaked = sorted(
            name for name in vars(app_module)
            if name.startswith(("_v23_4_", "_v24_8_3_", "_v24_9_1_"))
        )
        assert not leaked, f"version-prefixed identifiers back in Live/app.py: {leaked}"

    def test_the_service_modules_build_on_their_own(self):
        """The layout builders must work without importing Live/app.py.

        This is the regression that caused the duplicate in the first place
        (bd ReEquity-68o.1). Commit 828355c deleted
        services/data_catalog/quant_dashboard_ui.py and rebuilt the screen
        natively, but services/quant_dashboard/ui.py was left importing that
        deleted module behind a bare try/except. So build_quant_dashboard_layout
        raised RuntimeError on every call, the tab never rendered from the
        service package, and a working copy was written inline in app.py
        instead - two implementations of one concept.

        A module that only works because app.py happens to have imported
        something first is the same trap, so build both here directly.
        """
        from services.quant_dashboard.ui import build_quant_dashboard_layout
        from services.research_loop.ui import build_research_loop_panel

        panel = build_research_loop_panel()
        assert getattr(panel, "id", None) == "research-loop-controls-panel"

        page = build_quant_dashboard_layout(extra_panels=[panel])
        page_ids = _ids(page)
        required = {
            "quant-dashboard-native-refresh",
            "quant-dashboard-row-limit",
            "quant-dashboard-native-repo-root",
            "quant-dashboard-native-status",
            "quant-dashboard-native-counts",
            "quant-dashboard-native-sections",
            "research-loop-controls-panel",
        }
        missing = sorted(required - page_ids)
        assert not missing, f"build_quant_dashboard_layout is missing {missing}"

    def test_extra_panels_land_between_the_controls_and_the_status_panel(self):
        """Position is part of the contract the injection used to provide.

        The old block spliced the panel in at children[2] of the page, which
        put it after the controls card and before the status panel. extra_panels
        replaces that hardcoded index, so pin the resulting order - otherwise
        "it renders somewhere" would count as a pass.
        """
        from services.quant_dashboard.ui import build_quant_dashboard_layout

        import dash.html as html

        marker = html.Div(id="test-extra-panel-marker")
        page = build_quant_dashboard_layout(extra_panels=[marker])
        order = [getattr(c, "id", None) for c in page.children]
        assert order.index("test-extra-panel-marker") < order.index("quant-dashboard-native-status"), (
            f"extra panel is not before the status panel; order is {order}"
        )

    def test_the_page_builds_with_no_extra_panels(self):
        """extra_panels defaults to empty, so the Quant Dashboard does not
        depend on the Research Loop module to render."""
        from services.quant_dashboard.ui import build_quant_dashboard_layout

        page = build_quant_dashboard_layout()
        assert "quant-dashboard-native-refresh" in _ids(page)
        assert "research-loop-controls-panel" not in _ids(page)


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
            ".research-loop-controls-panel",
            ".research-loop-run-button",
        ]
        missing = [cls for cls in required if cls not in css]
        assert not missing, f"main-tab styles missing from served stylesheet: {missing}"
