"""Two-level navigation: a row of groups above the screen tabs.

Why (bd ReEquity-3d0.2): ReEquity is a research tool (bd ReEquity-8ez), so
Research is the first group and the screen the app opens on, and the trading
surfaces (Watch replay, AI Auto Lab) sit under Backtest instead of near the
front of a flat bar.

Why "main-tabs" still means "the visible screen": about forty callbacks in
callbacks.py read main-tabs.value and compare it
with screen values such as "dashboard" and "watch". The screens therefore stay
in that ONE dcc.Tabs with their existing values. The group bar ("nav-groups")
only selects a screen in the chosen group and sets main-tabs.className; the
stylesheet uses that class to hide the other groups' screen tabs, and hides the
screen row entirely when a group has a single screen.
"""
from __future__ import annotations

from dash import Input, Output, State, dcc

SCREEN_GROUPS: tuple[tuple[str, str, tuple[str, ...]], ...] = (
    ("research", "Research", ("newsroom", "trends")),
    ("markets", "Markets", ("dashboard",)),
    ("backtest", "Backtest", ("watch", "auto-lab")),
    # One screen since bd ReEquity-3d0.6 merged the Data Library into the
    # Experiments tab; the group bar hides the screen row for a single screen.
    ("data", "Data", ("experiments",)),
    ("settings", "Settings", ("settings",)),
)

_DEFAULT_GROUP = SCREEN_GROUPS[0][0]
_SCREENS_BY_GROUP = {value: screens for value, _, screens in SCREEN_GROUPS}
_GROUP_BY_SCREEN = {
    screen: value for value, _, screens in SCREEN_GROUPS for screen in screens
}


def _known_group(group) -> str:
    return group if group in _SCREENS_BY_GROUP else _DEFAULT_GROUP


def screens_of(group) -> tuple[str, ...]:
    """Screen values in ``group``; empty for an unknown group."""
    return _SCREENS_BY_GROUP.get(group, ())


def group_of(screen) -> str:
    """The group holding ``screen``; an unknown screen belongs to Research."""
    return _GROUP_BY_SCREEN.get(screen, _DEFAULT_GROUP)


def screen_bar_class(group) -> str:
    """className for main-tabs while ``group`` is selected."""
    group = _known_group(group)
    classes = f"main-tabs show-{group}"
    if len(_SCREENS_BY_GROUP[group]) == 1:
        classes += " single-screen"
    return classes


def screen_tab_class(screen) -> str:
    """className for one screen tab, naming the group it belongs to."""
    return f"main-tab group-{group_of(screen)}"


def select_group(group, current_screen) -> tuple[str, str]:
    """Screen to show and main-tabs className after choosing ``group``.

    The current screen is kept when it already belongs to the group, so
    re-selecting a group never throws the user back to its first screen.
    """
    group = _known_group(group)
    screens = _SCREENS_BY_GROUP[group]
    screen = current_screen if current_screen in screens else screens[0]
    return screen, screen_bar_class(group)


def build_navigation_layout():
    """The group bar. Its tabs carry no content: screens live in main-tabs."""
    return dcc.Tabs(
        id="nav-groups",
        value=_DEFAULT_GROUP,
        className="nav-groups",
        children=[
            dcc.Tab(
                label=label,
                value=value,
                className="nav-group",
                selected_className="nav-group-selected",
            )
            for value, label, _ in SCREEN_GROUPS
        ],
    )


def register_navigation_callbacks(app) -> None:
    @app.callback(
        Output("main-tabs", "value"),
        Output("main-tabs", "className"),
        Input("nav-groups", "value"),
        State("main-tabs", "value"),
        # The layout already opens consistent (research / newsroom); an
        # initial call would only re-fire every main-tabs consumer.
        prevent_initial_call=True,
    )
    def show_group(group, current_screen):
        return select_group(group, current_screen)
