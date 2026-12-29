"""Dash option lists read as values, not as upper-cased field labels.

bd ReEquity-3d0.9, D2 follow-up (owner: "the sources in the Research Room
[are] too small"). Dash 4.5 renders every option - Checklist, RadioItems and
the open dropdown menu - as::

    <label class="dash-options-list-option ...">
      <span class="dash-options-list-option-wrapper"><input ...></span>
      <span class="dash-options-list-option-text {labelClassName}">...</span>
    </label>

Measured in real Firefox before this fix: the app's field-label rule matched
those <label>s, so every option in an open dropdown (#trends-transform) was
upper-cased, letter-spaced 0.78px and 35px tall, and the Newsroom source
checklist rows were 34px for one line of 12px text. ``labelClassName`` lands
on the text span, so the 7px gap the WIP set on ``.newsroom-check-label``
never separated the checkbox from its name.
"""

from __future__ import annotations

import pytest
from stylesheet import css_rules, declarations

pytestmark = pytest.mark.smoke

OPTION = ".dash-options-list-option"


@pytest.fixture(scope="module")
def rules():
    return css_rules()


def test_the_field_label_rule_does_not_match_option_labels(rules) -> None:
    label_rules = [
        selectors
        for media, selectors, decls in rules
        if not media
        and decls.get("text-transform") == "uppercase"
        and ".newsroom-label" in selectors
    ]
    assert label_rules, "could not find the shared field-label rule"
    for selectors in label_rules:
        assert "label" not in selectors, (
            "a bare `label` selector upper-cases every Dash option (dropdown menus, "
            "checklists, radios): exclude .dash-options-list-option"
        )
        assert f"label:where(:not({OPTION}))" in selectors, (
            "keep the exclusion inside :where() so the rule keeps the specificity "
            "of a plain `label` and later single-class rules still override it"
        )


@pytest.mark.parametrize("container", [".dash-checklist", ".dash-radioitems"])
def test_checklist_and_radio_options_are_spaced_values_on_the_dark_panel(rules, container) -> None:
    option = declarations(rules, f"{container} {OPTION}")
    assert option.get("text-transform") == "none"
    assert option.get("gap"), "the gap belongs on the option label, around the checkbox"
    assert option.get("color") == "var(--ink)", "Dash's default option colour is dark-on-white"
    assert option.get("margin") == "0"


def test_newsroom_source_checklist_uses_dash_option_markup() -> None:
    """The CSS above targets Dash's option classes; pin that the sources are a Checklist."""
    from dash import dcc
    from ui.newsroom_ui import build_newsroom_tab

    stack = [build_newsroom_tab()]
    while stack:
        node = stack.pop()
        if isinstance(node, (list, tuple)):
            stack.extend(node)
            continue
        if getattr(node, "id", None) == "newsroom-source-filter":
            assert isinstance(node, dcc.Checklist)
            assert "newsroom-checklist" in node.className.split()
            return
        children = getattr(node, "children", None)
        if children is not None:
            stack.append(children)
    pytest.fail("#newsroom-source-filter not found")


def test_empty_result_lists_do_not_render_as_bars(rules) -> None:
    for selector in (".newsroom-result-checklist:empty", ".newsroom-results-list:empty"):
        assert declarations(rules, selector).get("display") == "none", (
            f"{selector}: a padded, bordered empty box rendered as a 26px bar"
        )
