"""The layout-id <-> callback-id contract, in both directions.

Live/app.py sets ``suppress_callback_exceptions=True``, so Dash never complains
about an id mismatch:

- a callback wired to an id the layout does not emit is a dead control, and
- a layout component no callback reads or writes is inert state or an inert
  feature (bd ReEquity-3dy found four: ``zoom-state``,
  ``newsroom-rejected-recommendations-store``, ``autolab-safety-status`` and
  ``official-evidence-preview-disabled``).

Both look like a working app. This file makes both fail the suite.

The id source is the real ``app.layout``. Every screen in this app is built
eagerly into it, so the zero-argument ``build_*`` functions in ``Live/ui``
contribute no id the mounted layout lacks (checked when this test was
written). Counting a builder's ids without checking it is mounted would hide
exactly the defect this file guards: a callback wired to a builder nobody
renders.

Pattern-matching ids are compared as patterns, not skipped: a wildcard
(MATCH / ALL / ALLSMALLER) callback id is satisfied by any layout dict id with
the same keys and equal fixed values, and a layout dict id is referenced when
any callback pattern matches it. bd ReEquity-37j.4 will move every callback out
of Live/callbacks.py; this contract is what catches an id lost on the way.
"""
from __future__ import annotations

import json
from collections.abc import Iterable

import pytest
from dash.development.base_component import Component

pytestmark = pytest.mark.smoke

# Layout ids that deliberately have no callback: containers that exist for
# structure or styling. This list may only SHRINK. A newly orphaned store or
# status element must be wired or deleted, never added here;
# test_allowlist_has_no_stale_entries fails when an entry gets wired or removed,
# so a fixed entry cannot linger and excuse a later regression.
LAYOUT_IDS_WITHOUT_CALLBACKS: frozenset[str] = frozenset(
    {
        "data-library-postgres-status-panel",
        "data-library-root",
        "main-autolab-memory-packet-panel",
        "replay-range-job-panel",
        "research-analyst-panel",
        "research-loop-controls-panel",
        "settings-tab",
        "strategy-lab-inner-tabs",
    }
)


# ---------------------------------------------------------------------------
# Collection and matching. Pure functions of (layout, callback_map) so the
# pattern handling can be exercised on a tiny synthetic app below.
# ---------------------------------------------------------------------------


def _components(root) -> Iterable[Component]:
    """Every component reachable from ``root`` through ANY component-valued prop.

    Walking only ``children`` would miss components placed in other props
    (a Tab ``label``, a Loading ``custom_spinner``), and such a component's id
    would then be misreported as missing.
    """
    stack = [root]
    while stack:
        item = stack.pop()
        if isinstance(item, (list, tuple)):
            stack.extend(item)
            continue
        if not isinstance(item, Component):
            continue
        yield item
        for prop in item._prop_names:
            value = getattr(item, prop, None)
            if isinstance(value, (Component, list, tuple)):
                stack.append(value)


def _parse_id(raw):
    """A str id stays a str; a dict id (or its JSON form) becomes a dict.

    Dash serialises pattern ids in ``callback_map`` input/state entries as JSON
    strings with wildcards as one-element lists, e.g. ``{"index":["MATCH"]}``.
    """
    if isinstance(raw, dict):
        return json.loads(json.dumps(raw, sort_keys=True, default=lambda w: [str(w)]))
    if isinstance(raw, str) and raw.startswith("{"):
        return json.loads(raw)
    return raw


def _key(cid) -> str:
    return cid if isinstance(cid, str) else json.dumps(cid, sort_keys=True)


def _matches(pattern, layout_id) -> bool:
    """Does callback id ``pattern`` address the layout component ``layout_id``?"""
    if isinstance(pattern, str) or isinstance(layout_id, str):
        return pattern == layout_id
    if set(pattern) != set(layout_id):
        return False
    return all(
        isinstance(value, list) or value == layout_id[name]  # list == wildcard
        for name, value in pattern.items()
    )


def layout_ids(layout) -> list:
    return [_parse_id(c.id) for c in _components(layout) if getattr(c, "id", None) is not None]


def callback_ids(callback_map) -> list[tuple[str, object]]:
    """``(callback label, id)`` for every Output, Input and State of every callback."""
    found: list[tuple[str, object]] = []
    for label, entry in callback_map.items():
        outputs = entry.get("output")
        outputs = outputs if isinstance(outputs, (list, tuple)) else [outputs]
        for out in outputs:
            if out is not None:
                found.append((label, _parse_id(out.component_id_str())))
        for dep in [*(entry.get("inputs") or []), *(entry.get("state") or [])]:
            found.append((label, _parse_id(dep["id"])))
    return found


def dead_callback_ids(layout, callback_map) -> dict[str, list[str]]:
    """Callback ids no layout component answers to, with the callbacks using them."""
    emitted = layout_ids(layout)
    dead: dict[str, list[str]] = {}
    for label, cid in callback_ids(callback_map):
        if not any(_matches(cid, lid) for lid in emitted):
            dead.setdefault(_key(cid), []).append(label)
    return dead


def inert_layout_ids(layout, callback_map) -> set[str]:
    """Layout ids no callback reads or writes."""
    referenced = [cid for _, cid in callback_ids(callback_map)]
    return {
        _key(lid)
        for lid in layout_ids(layout)
        if not any(_matches(cid, lid) for cid in referenced)
    }


# ---------------------------------------------------------------------------
# The contract, held against the real app.
# ---------------------------------------------------------------------------


@pytest.fixture(scope="module")
def dash_app(app_module):
    callback_map = getattr(app_module.app, "callback_map", {}) or {}
    assert callback_map, "no callbacks registered at all — registration failed"
    return app_module.app


def test_every_callback_id_is_emitted_by_the_layout(dash_app):
    dead = dead_callback_ids(dash_app.layout, dash_app.callback_map)
    assert not dead, (
        "callbacks reference ids no layout component emits, so they can never "
        f"fire: {dead}. Fix the id or delete the callback."
    )


def test_no_layout_id_is_inert_unless_allowlisted(dash_app):
    inert = inert_layout_ids(dash_app.layout, dash_app.callback_map)
    new = sorted(inert - LAYOUT_IDS_WITHOUT_CALLBACKS)
    assert not new, (
        f"layout ids that no callback reads or writes: {new}. Wire them or "
        "delete them. Do not add them to LAYOUT_IDS_WITHOUT_CALLBACKS unless the "
        "component is a pure structural container."
    )


def test_allowlist_has_no_stale_entries(dash_app):
    """An allowlisted id that is now wired, or gone, must leave the list."""
    present = {_key(lid) for lid in layout_ids(dash_app.layout)}
    inert = inert_layout_ids(dash_app.layout, dash_app.callback_map)
    stale = sorted(
        cid for cid in LAYOUT_IDS_WITHOUT_CALLBACKS if cid not in present or cid not in inert
    )
    assert not stale, (
        f"remove these from LAYOUT_IDS_WITHOUT_CALLBACKS, they are wired or no "
        f"longer in the layout: {stale}"
    )


# ---------------------------------------------------------------------------
# Pattern-matching ids, on a synthetic app. The real app registers none today,
# so without these the pattern branch above would be untested.
# ---------------------------------------------------------------------------


def _pattern_app(button_type: str):
    from dash import ALL, MATCH, Dash, Input, Output, State, dcc, html

    app = Dash(__name__)
    app.layout = html.Div(
        [
            html.Button(id={"type": button_type, "index": 1}),
            html.Div(id={"type": "out", "index": 1}),
            html.Div(id="plain-target"),
            # A component held in a prop other than ``children``.
            dcc.Loading(custom_spinner=html.Span(id="spinner-text")),
        ]
    )

    @app.callback(
        Output({"type": "out", "index": MATCH}, "children"),
        Input({"type": "btn", "index": MATCH}, "n_clicks"),
    )
    def per_item(_n):
        return ""

    @app.callback(
        Output("plain-target", "children"),
        Output("spinner-text", "children"),
        Input({"type": "btn", "index": ALL}, "n_clicks"),
        State({"type": "out", "index": ALL}, "children"),
    )
    def all_items(_n, _children):
        return "", ""

    return app


def test_wildcard_callback_ids_resolve_against_layout_dict_ids():
    app = _pattern_app(button_type="btn")
    assert dead_callback_ids(app.layout, app.callback_map) == {}
    assert inert_layout_ids(app.layout, app.callback_map) == set()


def test_a_wildcard_id_no_layout_component_matches_is_reported():
    app = _pattern_app(button_type="renamed-btn")
    dead = dead_callback_ids(app.layout, app.callback_map)
    assert set(dead) == {
        json.dumps({"index": ["MATCH"], "type": "btn"}, sort_keys=True),
        json.dumps({"index": ["ALL"], "type": "btn"}, sort_keys=True),
    }
    # And the renamed button is inert from the other side.
    assert inert_layout_ids(app.layout, app.callback_map) == {
        json.dumps({"index": 1, "type": "renamed-btn"}, sort_keys=True)
    }
