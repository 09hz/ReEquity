"""Two-level navigation: research first, trading surfaces demoted.

bd ReEquity-3d0.2 implements the repositioning decision (bd ReEquity-8ez):
ReEquity is a research tool, so research is the first thing a user sees, and
the deepest trading surface (Watch replay) is no longer second in the bar.

The shape (owner decision, 2026-12-22): a row of group tabs on top
("nav-groups"), each holding its screens as sub-tabs. The screens stay in ONE
dcc.Tabs, "main-tabs", whose value is still the visible screen. About forty
callbacks read main-tabs.value and compare it with "dashboard" / "watch";
keeping that contract means none of them changes. Choosing a group selects a
screen in that group, and CSS hides the other groups' screen tabs.
"""
from __future__ import annotations

import re

import pytest

from ui import navigation


def _flat_screens():
    return [screen for _, _, screens in navigation.SCREEN_GROUPS for screen in screens]


def _by_id(layout, wanted):
    stack = [layout]
    while stack:
        node = stack.pop()
        if isinstance(node, (list, tuple)):
            stack.extend(node)
            continue
        if node is None or isinstance(node, (str, int, float, bool)):
            continue
        if getattr(node, "id", None) == wanted:
            return node
        children = getattr(node, "children", None)
        if children is not None:
            stack.append(children)
    return None


def _tab_children(tabs):
    children = tabs.children if isinstance(tabs.children, (list, tuple)) else [tabs.children]
    return [c for c in children if type(c).__name__ == "Tab"]


# --- the group table ---------------------------------------------------------


def test_research_is_first_and_settings_is_last():
    groups = [value for value, _, _ in navigation.SCREEN_GROUPS]
    assert groups[0] == "research"
    assert groups[-1] == "settings"
    assert "newsroom" in navigation.screens_of("research")


def test_trading_surfaces_are_demoted_out_of_the_first_two_groups():
    early = set(navigation.screens_of(navigation.SCREEN_GROUPS[0][0]))
    early |= set(navigation.screens_of(navigation.SCREEN_GROUPS[1][0]))
    assert not early & {"watch", "auto-lab"}


def test_every_screen_belongs_to_exactly_one_group():
    screens = _flat_screens()
    assert len(screens) == len(set(screens))
    for value, _, members in navigation.SCREEN_GROUPS:
        for screen in members:
            assert navigation.group_of(screen) == value


def test_group_of_an_unknown_screen_is_the_first_group():
    assert navigation.group_of("no-such-screen") == "research"


# --- choosing a group ----------------------------------------------------------


def test_choosing_a_group_opens_its_first_screen():
    # Was "data-library": that screen was merged into Experiments (bd ReEquity-3d0.6).
    screen, _ = navigation.select_group("backtest", "newsroom")
    assert screen == "watch"
    screen, _ = navigation.select_group("data", "newsroom")
    assert screen == "experiments"


def test_choosing_the_current_group_keeps_the_current_screen():
    screen, _ = navigation.select_group("data", "experiments")
    assert screen == "experiments"


def test_an_unknown_group_falls_back_to_research():
    screen, bar_class = navigation.select_group("nonsense", "watch")
    assert screen == "newsroom"
    assert bar_class == navigation.screen_bar_class("research")


def test_the_screen_bar_names_its_group():
    assert "show-data" in navigation.screen_bar_class("data").split()
    assert "main-tabs" in navigation.screen_bar_class("data").split()


def test_a_single_screen_group_hides_the_screen_bar():
    for value, _, members in navigation.SCREEN_GROUPS:
        classes = navigation.screen_bar_class(value).split()
        assert ("single-screen" in classes) == (len(members) == 1), value


def test_each_screen_tab_is_classed_with_its_group():
    for screen in _flat_screens():
        classes = navigation.screen_tab_class(screen).split()
        assert "main-tab" in classes
        assert f"group-{navigation.group_of(screen)}" in classes


# --- the live layout -------------------------------------------------------------


def test_the_group_bar_sits_above_the_screen_bar(app_module):
    shell = app_module.app.layout.children
    ids = [getattr(c, "id", None) for c in shell]
    assert "nav-groups" in ids and "main-tabs" in ids
    assert ids.index("nav-groups") < ids.index("main-tabs")


def test_the_group_bar_lists_every_group_in_order(app_module):
    groups = _by_id(app_module.app.layout, "nav-groups")
    assert [t.value for t in _tab_children(groups)] == [v for v, _, _ in navigation.SCREEN_GROUPS]
    assert [t.label for t in _tab_children(groups)] == [l for _, l, _ in navigation.SCREEN_GROUPS]
    assert groups.value == "research"


def test_the_app_opens_on_research(app_module):
    screens = _by_id(app_module.app.layout, "main-tabs")
    assert screens.value == navigation.screens_of("research")[0]
    assert screens.className == navigation.screen_bar_class("research")


def test_screens_are_declared_in_group_order_and_none_is_missing(app_module):
    screens = _by_id(app_module.app.layout, "main-tabs")
    assert [t.value for t in _tab_children(screens)] == _flat_screens()


def test_screen_tabs_carry_their_group_class(app_module):
    screens = _by_id(app_module.app.layout, "main-tabs")
    for tab in _tab_children(screens):
        assert tab.className == navigation.screen_tab_class(tab.value), tab.value


def test_choosing_a_group_drives_the_screen_bar(app_module):
    wired = [
        cb for cb in app_module.app.callback_map.values()
        if any(i.get("id") == "nav-groups" and i.get("property") == "value" for i in cb.get("inputs", []))
    ]
    assert len(wired) == 1, "exactly one callback should react to the group bar"
    output = str(wired[0].get("output", ""))
    assert "main-tabs.value" in output and "main-tabs.className" in output


def test_navigation_registration_is_health_checked(app_module):
    recorded = {r.name: r for r in app_module.STARTUP_HEALTH.subsystems}
    assert "NAVIGATION" in recorded


def test_the_stylesheet_hides_other_groups_screens(app_module):
    client = app_module.app.server.test_client()
    css = client.get("/assets/style.workstation.css").get_data(as_text=True)
    for value, _, _ in navigation.SCREEN_GROUPS:
        rule = re.compile(
            rf"\.main-tabs\.show-{value}\s+\.main-tab:not\(\.group-{value}\)[^{{]*\{{[^}}]*display:\s*none",
        )
        assert rule.search(css), f"no CSS rule hides non-{value} screens"
    assert re.search(r"\.main-tabs\.single-screen[^{]*\{[^}]*display:\s*none", css)
    assert ".nav-groups" in css and ".nav-group-selected" in css
