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
from pathlib import Path

import pytest

pytestmark = pytest.mark.smoke

REPO_ROOT = Path(__file__).resolve().parents[1]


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
        if type(component).__name__ == "Tab" and getattr(component, "value", None) == "quant-dashboard":
            return component
    return None


class TestQuantDashboardNativeTab:
    """Replaces self_test_v24_8_3.py."""

    def test_native_tab_exists(self, app_module):
        tab = _quant_tab(app_module.app.layout)
        assert tab is not None, "no Tab with value 'quant-dashboard' in the layout"
        assert getattr(tab, "label", None) == "Quant Dashboard"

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
        """The refresh button and backend selector the native tab is driven by."""
        ids = _ids(app_module.app.layout)
        required = {
            "quant-dashboard-native-refresh",
            "quant-dashboard-native-backend",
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
        # "charts" is the stale value still carried by the Settings tab
        # (bd ReEquity-3d0.4); assert on the value the layout actually uses.
        assert values[-1] == "charts", (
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
            "research-loop-backend",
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


class TestStylesheet:
    """CSS has no behaviour to exercise, so these stay content checks — but
    they are checks on the stylesheet itself, not on app.py's comments."""

    def test_required_css_classes_exist(self):
        css_files = list((REPO_ROOT / "Live" / "assets").glob("*.css"))
        assert css_files, "no stylesheets found under Live/assets/"
        css = "\n".join(p.read_text(encoding="utf-8", errors="replace") for p in css_files)

        required = [
            ".quant-native-page",
            ".quant-native-controls",
            ".research-loop-controls-panel",
            ".research-loop-run-button",
        ]
        missing = [cls for cls in required if cls not in css]
        assert not missing, f"CSS classes missing from Live/assets: {missing}"
