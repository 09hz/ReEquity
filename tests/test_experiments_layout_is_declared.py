"""The Experiments layout and callbacks are declared, not grafted on.

Before bd ReEquity-68o.3 the Data Library reached the screen through stacked
wrappers: module-level rebindings that replaced the public names with
closures, each installed inside a bare ``try/except`` that printed one line and
left the *unwrapped* original bound. A failure therefore produced a silently
missing component while the app reported itself healthy.

The component those wrappers existed to attach -- a database-server status
panel -- was deleted with the rest of the PostgreSQL support in bd
ReEquity-vn8. Then bd ReEquity-3d0.6 merged the Data Library into the
Experiments tab (its catalog browser is the "All artifacts" view) and deleted
``ui/data_library_ui.py`` and ``services/data_catalog/data_library_callbacks.py``.
The properties this file held for them now hold for the merged package: no
wrapper machinery, idempotent registration, no disk side effects when building
the layout, and no trace of the deleted panel.
"""

from __future__ import annotations


import dash
from deleted_code import importable_code_remains

from services.experiments import callbacks as experiments_callbacks
from services.experiments import ui as experiments_ui
from services.experiments.ui import build_experiments_layout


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


def test_the_exported_names_are_not_rebound_wrappers():
    """The pre-68o.3 wrappers left ``_v24_1_original_*`` names in module globals."""
    for module in (experiments_ui, experiments_callbacks):
        leaked = [name for name in vars(module) if "_v24_1_" in name or "_v23_4_" in name]
        assert not leaked, f"wrapper machinery in {module.__name__}: {leaked}"


def test_the_merged_modules_are_gone():
    """Rule 6: the loser of the merge is deleted, not left beside the winner."""
    assert not importable_code_remains("ui.data_library_ui")
    assert not importable_code_remains("services.data_catalog.data_library_callbacks")
    assert not importable_code_remains("services.quant_dashboard")


def test_registration_is_idempotent():
    """app.py registers once, but nothing in the type system enforces that."""
    app = dash.Dash(__name__, suppress_callback_exceptions=True)
    app.layout = build_experiments_layout()

    experiments_callbacks.register_experiments_callbacks(app)
    first = len(app.callback_map)
    experiments_callbacks.register_experiments_callbacks(app)
    second = len(app.callback_map)

    assert first == second, f"re-registering changed the callback count: {first} -> {second}"


def test_the_layout_builds_without_a_database_present(tmp_path, monkeypatch):
    """Local-first: no catalog must still render, and create nothing.

    Building this layout must not require a database connection, and must not
    create one as a side effect.
    """
    monkeypatch.chdir(tmp_path)
    layout = build_experiments_layout()
    assert {"data-library-preview", "experiments-run-artifact-preview"} <= _ids(layout)
    assert not list(tmp_path.iterdir()), (
        f"building the layout created files: {list(tmp_path.iterdir())}"
    )


def test_the_deleted_database_server_panel_is_gone():
    """bd ReEquity-vn8: the panel and its callbacks must not come back."""
    layout_ids = _ids(build_experiments_layout())
    leftover = sorted(i for i in layout_ids if i.startswith("data-library-pg-") or "postgres" in i)
    assert not leftover, f"deleted panel ids still in the layout: {leftover}"

    app = dash.Dash(__name__, suppress_callback_exceptions=True)
    app.layout = build_experiments_layout()
    experiments_callbacks.register_experiments_callbacks(app)
    outputs = " ".join(app.callback_map.keys())
    assert "data-library-pg-" not in outputs, outputs
