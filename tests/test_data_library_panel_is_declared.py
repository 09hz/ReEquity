"""The Data Library's PostgreSQL panel is part of the layout, not grafted on.

Before bd ReEquity-68o.3 this panel reached the screen through four stacked
wrappers around one component:

  1. a generated ``_v23_4_1_`` block at the bottom of ``Live/app.py`` that
     walked ``app.layout`` at import time and spliced the Data Library tab in,
  2. a second generated ``v23.4`` block in the same file doing it again,
  3. a module-level rebinding in ``ui/data_library_ui.py`` that replaced the
     public name ``build_data_library_layout`` with a wrapper which called the
     original, walked the returned tree hunting for
     ``#data-library-postgres-status-panel``, and appended the panel if it was
     missing,
  4. a matching rebinding in ``services/data_catalog/data_library_callbacks.py``
     that replaced ``register_data_library_callbacks`` to tack the Postgres
     callbacks on afterwards.

Layers 1 and 2 went with bd ReEquity-3d0.1; 3 and 4 with bd ReEquity-68o.3.

Each wrapper was installed inside a bare ``try/except`` whose handler printed
one line and left the *unwrapped* original bound. A failure therefore produced
a silently missing panel while the app reported itself healthy -- the failure
mode AGENTS.md describes as "a substantially broken app therefore looks like a
working one". These tests assert the panel arrives declaratively, so that a
wiring mistake is an ImportError at module load rather than an absence at
render time.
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


PANEL_ID = "data-library-postgres-status-panel"


def test_postgres_panel_is_a_direct_child_of_the_data_library_layout():
    """Not merely present somewhere: a declared child of the layout root.

    The old wrapper appended it to the root's children too, so position alone
    does not discriminate -- but if a future change reintroduces a splice at
    some nested index, this pins where it belongs.
    """
    layout = build_data_library_layout()
    assert any(
        getattr(child, "id", None) == PANEL_ID for child in layout.children
    ), f"{PANEL_ID} is not a direct child of the Data Library layout"


def test_the_panel_carries_its_controls():
    """A placeholder div with the right id would satisfy the test above."""
    ids = _ids(build_data_library_layout())
    assert PANEL_ID in ids
    for control in (
        "data-library-pg-check-btn",
        "data-library-pg-ingest-btn",
        "data-library-pg-status-output",
        "data-library-pg-table-counts",
    ):
        assert control in ids, f"{control} missing from the Data Library layout"


def test_build_data_library_layout_is_not_a_rebound_wrapper():
    """The exported name must be the function defined in the module.

    This is the test that actually fails on the pre-68o.3 code: the wrapper was
    defined inside ``try:`` at module scope, so ``build_data_library_layout``
    resolved to a closure whose ``__qualname__`` was unchanged but whose
    ``__module__`` globals held ``_v24_1_original_build_data_library_layout``.
    Asserting the module is free of that machinery is the durable check.
    """
    leaked = [
        name
        for name in vars(data_library_ui)
        if "_v24_1_" in name or "_v23_4_" in name
    ]
    assert not leaked, f"wrapper machinery still in ui.data_library_ui: {leaked}"

    leaked_callbacks = [
        name
        for name in vars(data_library_callbacks)
        if "_v24_1_" in name or "_v23_4_" in name
    ]
    assert not leaked_callbacks, (
        f"wrapper machinery still in data_library_callbacks: {leaked_callbacks}"
    )


def test_registering_the_data_library_callbacks_also_registers_the_postgres_ones():
    """The Postgres callbacks must come along without a separate call site.

    app.py calls ``register_data_library_callbacks`` only; if the Postgres
    registration is ever dropped from inside it, the panel renders but its
    buttons do nothing -- which is exactly how it behaved when the wrapper's
    except branch fired.
    """
    app = dash.Dash(__name__, suppress_callback_exceptions=True)
    app.layout = build_data_library_layout()
    data_library_callbacks.register_data_library_callbacks(app)

    outputs = " ".join(app.callback_map.keys())
    assert "data-library-pg-status-output" in outputs, (
        "Postgres status callback was not registered by "
        "register_data_library_callbacks"
    )


def test_registration_is_idempotent():
    """app.py registers once, but nothing in the type system enforces that.

    The pre-68o.3 wrapper called the Postgres registration unconditionally,
    past the original's early return. That happened to be safe only because
    ``register_postgres_status_callbacks`` carries its own sentinel two modules
    away. The call now sits inside this function's own guard; this test holds
    that property locally.
    """
    app = dash.Dash(__name__, suppress_callback_exceptions=True)
    app.layout = build_data_library_layout()

    data_library_callbacks.register_data_library_callbacks(app)
    first = len(app.callback_map)
    data_library_callbacks.register_data_library_callbacks(app)
    second = len(app.callback_map)

    assert first == second, (
        f"re-registering changed the callback count: {first} -> {second}"
    )


def test_the_layout_builds_without_a_database_present(tmp_path, monkeypatch):
    """Local-first: no PostgreSQL, and no catalog, must still render.

    A stock install runs on SQLite with no PostgreSQL server (AGENTS.md), so
    building this layout must not require a live connection, and must not
    create one as a side effect.
    """
    monkeypatch.chdir(tmp_path)
    layout = build_data_library_layout()
    assert PANEL_ID in _ids(layout)
    assert not list(tmp_path.iterdir()), (
        f"building the layout created files: {list(tmp_path.iterdir())}"
    )
