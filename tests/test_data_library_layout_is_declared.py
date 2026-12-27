"""The Data Library layout and callbacks are declared, not grafted on.

Before bd ReEquity-68o.3 the Data Library reached the screen through stacked
wrappers: module-level rebindings in ``ui/data_library_ui.py`` and
``services/data_catalog/data_library_callbacks.py`` that replaced the public
names with closures, each installed inside a bare ``try/except`` that printed
one line and left the *unwrapped* original bound. A failure therefore produced
a silently missing component while the app reported itself healthy.

The component those wrappers existed to attach -- a database-server status
panel -- was deleted with the rest of the PostgreSQL support in bd
ReEquity-vn8. The tests that pinned its position and controls went with it;
what remains here holds the properties that outlived it: no wrapper
machinery, idempotent registration, no disk side effects when building the
layout, and no trace of the deleted panel.
"""

from __future__ import annotations

import dash

from services.data_catalog import data_library_callbacks
from ui import data_library_ui
from ui.data_library_ui import build_data_library_layout


def _walk(component):
    """Yield every component in a Dash tree."""
    stack = [component]
    while stack:
        item = stack.pop()
        if item is None:
            continue
        if isinstance(item, (list, tuple)):
            stack.extend(item)
            continue
        yield item
        children = getattr(item, "children", None)
        if isinstance(children, (list, tuple)):
            stack.extend(children)
        elif children is not None and not isinstance(children, str):
            stack.append(children)


def _ids(component) -> set[str]:
    found = set()
    for item in _walk(component):
        ident = getattr(item, "id", None)
        if isinstance(ident, str):
            found.add(ident)
    return found


def test_build_data_library_layout_is_not_a_rebound_wrapper():
    """The exported names must be the functions defined in their modules.

    The pre-68o.3 wrappers were defined inside ``try:`` at module scope and
    left ``_v24_1_original_*`` names in the module globals. Asserting the
    modules are free of that machinery is the durable check.
    """
    leaked = [name for name in vars(data_library_ui) if "_v24_1_" in name or "_v23_4_" in name]
    assert not leaked, f"wrapper machinery still in ui.data_library_ui: {leaked}"

    leaked_callbacks = [
        name for name in vars(data_library_callbacks) if "_v24_1_" in name or "_v23_4_" in name
    ]
    assert not leaked_callbacks, (
        f"wrapper machinery still in data_library_callbacks: {leaked_callbacks}"
    )


def test_registration_is_idempotent():
    """app.py registers once, but nothing in the type system enforces that."""
    app = dash.Dash(__name__, suppress_callback_exceptions=True)
    app.layout = build_data_library_layout()

    data_library_callbacks.register_data_library_callbacks(app)
    first = len(app.callback_map)
    data_library_callbacks.register_data_library_callbacks(app)
    second = len(app.callback_map)

    assert first == second, f"re-registering changed the callback count: {first} -> {second}"


def test_the_layout_builds_without_a_database_present(tmp_path, monkeypatch):
    """Local-first: no catalog must still render, and create nothing.

    Building this layout must not require a database connection, and must not
    create one as a side effect.
    """
    monkeypatch.chdir(tmp_path)
    layout = build_data_library_layout()
    assert "data-library-preview" in _ids(layout)
    assert not list(tmp_path.iterdir()), (
        f"building the layout created files: {list(tmp_path.iterdir())}"
    )


def test_the_deleted_database_server_panel_is_gone():
    """bd ReEquity-vn8: the panel and its callbacks must not come back."""
    layout_ids = _ids(build_data_library_layout())
    leftover = sorted(i for i in layout_ids if i.startswith("data-library-pg-") or "postgres" in i)
    assert not leftover, f"deleted panel ids still in the layout: {leftover}"

    app = dash.Dash(__name__, suppress_callback_exceptions=True)
    app.layout = build_data_library_layout()
    data_library_callbacks.register_data_library_callbacks(app)
    outputs = " ".join(app.callback_map.keys())
    assert "data-library-pg-" not in outputs, outputs
