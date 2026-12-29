"""Every registered callback is wired to real components, real properties and a
function that can accept what Dash will pass it.

``Live/app.py`` sets ``suppress_callback_exceptions=True``, and Dash only checks
wiring in the browser, so none of these defects fails at import or at boot:

- an Output/Input/State whose property the component does not have
  (``Output("main-autolab-run-universe", "disabledd")``) is silently ignored;
- two callbacks claiming one Output without ``allow_duplicate`` is a
  front-end error the server never sees;
- a callback with more Inputs+States than parameters raises ``TypeError``
  on the first click, inside a request, and the control just stops working;
- a callback that is no longer registered at all is indistinguishable from
  one that never fires.

tests/test_layout_ids_match_callback_ids.py checks that each id exists. This
file checks the rest, and pins the full wiring (which function owns which
(id, property) as Output, Input or State) as a golden record. bd ReEquity-37j.4
will move every callback out of Live/callbacks.py; that move must not change a
single line of the record. bd ReEquity-10z.

The layout source is the real ``app.layout``: every screen is built eagerly
into it (see the module docstring of the layout-id test), so there is no lazily
rendered tab layout to add.
"""

from __future__ import annotations

import inspect
import json
from collections import defaultdict

import pytest
from test_layout_ids_match_callback_ids import _components, _key, _matches, _parse_id

pytestmark = pytest.mark.smoke

# 60 server callbacks + 2 clientside callbacks (the watch loading overlay and
# the leave guard). Changing this number is a deliberate act: if you added or
# deleted a callback on purpose, update it together with the golden record. If
# you were moving callbacks between modules (bd ReEquity-37j.4), a changed
# count means a registration was lost or doubled on the way.
# 63 -> 62: the Data Library PostgreSQL status callback was deleted with all
# PostgreSQL support (bd ReEquity-vn8).
# 62 -> 63 -> 62 (bd ReEquity-3d0.7): Auto Lab's Theme run mode added
# run_theme_from_browser, then the Research Loop it replaced was deleted with
# its run_loop_from_browser callback.
# 62 -> 64 (bd ReEquity-3d0.6): the Data Library tab (4 callbacks) and the
# Experiments tab (1) merged into one Experiments tab with 7: the four catalog
# callbacks moved unchanged in role, plus the run master list, the run detail
# pane and the run-artifact preview, replacing the one sections refresh.
# 64 -> 65 (bd ReEquity-ffe): render_subsystem_health fills the Settings
# health panel at request time instead of freezing it in the layout.
# 65 -> 66 (bd ReEquity-liz.12.3): show_country_comparison charts one World
# Bank indicator across countries on the Economic Trends screen.
# 66 -> 67 (bd ReEquity-liz.12.4): hand_off_to_brief appends the charted trend
# observations to the Newsroom research brief.
# 67 -> 71 (bd ReEquity-bhp): the setup keys form - control_setup_modal,
# request_setup_modal, submit_setup_form and render_setup_status.
EXPECTED_CALLBACK_COUNT = 71

# Wiring the dropped Auto Lab self-test checked by source-text substring
# (bd ReEquity-37j.7). Held here as behaviour against the registered callbacks:
# (kind, component id, property). The golden record covers every callback; this
# list names the ones whose loss was previously reported by name.
REQUIRED_WIRING: tuple[tuple[str, str, str], ...] = (
    ("output", "main-autolab-capital-summary", "children"),
    ("output", "main-autolab-capital-store", "data"),
    ("state", "main-autolab-capital-store", "data"),
    ("input", "main-autolab-initial-cash", "value"),
    ("input", "main-autolab-target-cash", "value"),
    ("input", "main-autolab-cash-exposure", "value"),
    ("input", "main-autolab-sizing-mode", "value"),
    ("state", "main-autolab-rolling-windows", "value"),
    ("state", "main-autolab-rolling-commission", "value"),
    ("state", "main-autolab-rolling-slippage", "value"),
    ("state", "main-autolab-holdout-pct", "value"),
    ("output", "watch-symbol-dropdown", "value"),
    ("output", "paper-active-review-status", "children"),
    ("input", "main-autolab-paper-review-store", "data"),
    ("input", "ui-interval", "n_intervals"),
    ("state", "main-autolab-job-store", "data"),
    ("output", "main-autolab-universe-progress", "children"),
    ("output", "main-autolab-walk-forward-progress", "children"),
    ("output", "main-autolab-run-universe", "disabled"),
    ("output", "main-autolab-run-walk-forward", "disabled"),
)


# ---------------------------------------------------------------------------
# Detectors. Pure functions of (layout, callback_map) so each one is proven on
# a tiny synthetic app below, independently of the real app's current state.
# ---------------------------------------------------------------------------


def _outputs(entry) -> list:
    out = entry.get("output")
    if out is None:
        return []
    return list(out) if isinstance(out, (list, tuple)) else [out]


def _label(key: str, entry) -> str:
    fn = entry.get("callback")
    if fn is None:
        return f"<clientside {key[:60]}>"
    return getattr(inspect.unwrap(fn), "__name__", repr(fn))


def _dependencies(entry) -> list[tuple[str, object, str]]:
    """``(kind, parsed id, property)`` for every Output, Input and State."""
    deps = [
        ("output", _parse_id(o.component_id_str()), o.component_property) for o in _outputs(entry)
    ]
    deps += [("input", _parse_id(d["id"]), d["property"]) for d in entry.get("inputs") or []]
    deps += [("state", _parse_id(d["id"]), d["property"]) for d in entry.get("state") or []]
    return deps


def _accepts(component, prop: str) -> bool:
    if prop in component._prop_names:
        return True
    return any(prop.startswith(w) for w in getattr(component, "_valid_wildcard_attributes", []))


def wiring_problems(layout, callback_map) -> list[str]:
    """Every dependency whose id has no component, or whose property the component lacks."""
    components = [c for c in _components(layout) if getattr(c, "id", None) is not None]
    problems: list[str] = []
    for key, entry in callback_map.items():
        label = _label(key, entry)
        for kind, cid, prop in _dependencies(entry):
            targets = [c for c in components if _matches(cid, _parse_id(c.id))]
            if not targets:
                problems.append(f"{label}: {kind} id {_key(cid)!r} is not in the layout")
                continue
            for comp in targets:
                if not _accepts(comp, prop):
                    problems.append(
                        f"{label}: {kind} {_key(cid)}.{prop} -- "
                        f"{type(comp).__module__}.{type(comp).__name__} has no property {prop!r}"
                    )
    return problems


def conflicting_outputs(callback_map) -> dict[str, list[str]]:
    """Outputs claimed by more than one callback without ``allow_duplicate``.

    Dash allows any number of ``allow_duplicate=True`` claimants (each gets a
    unique hashed output id) next to at most ONE plain claimant. Two plain
    claimants produce the same output id, which the front end rejects.
    """
    plain: dict[str, list[str]] = defaultdict(list)
    for key, entry in callback_map.items():
        for out in _outputs(entry):
            if not getattr(out, "allow_duplicate", False):
                plain[f"{out.component_id_str()}.{out.component_property}"].append(
                    _label(key, entry)
                )
    return {target: owners for target, owners in plain.items() if len(owners) > 1}


def arity_mismatches(callback_map) -> list[str]:
    """Server callbacks whose function cannot be called with one positional
    argument per Input and State, which is exactly how Dash calls them."""
    problems: list[str] = []
    for key, entry in callback_map.items():
        fn = entry.get("callback")
        if fn is None:  # clientside: the function is JavaScript
            continue
        label = _label(key, entry)
        indices = entry.get("inputs_state_indices")
        flat = indices if isinstance(indices, list) else [indices]
        if any(not isinstance(i, int) for i in flat):
            problems.append(
                f"{label}: flexible (dict/grouped) callback signature -- extend this test to cover it"
            )
            continue
        supplied = len(entry.get("inputs") or []) + len(entry.get("state") or [])
        if entry.get("background") and (entry["background"] or {}).get("progress"):
            supplied += 1  # Dash prepends set_progress
        try:
            inspect.signature(fn).bind(*([None] * supplied))
        except TypeError as exc:
            problems.append(f"{label}: Dash supplies {supplied} positional args but {exc}")
    return problems


def wiring_record(callback_map) -> list[dict]:
    """Which function owns which (id, property) as Output, Input or State.

    Keyed by function name, not module: moving a callback to another module is
    not a wiring change, renaming its outputs or inputs is.
    """
    record = []
    for key, entry in callback_map.items():
        deps = _dependencies(entry)
        record.append(
            {
                "callback": _label(key, entry) if entry.get("callback") else "<clientside>",
                "outputs": [
                    f"{_key(_parse_id(o.component_id_str()))}.{o.component_property}"
                    + ("  (allow_duplicate)" if getattr(o, "allow_duplicate", False) else "")
                    for o in _outputs(entry)
                ],
                "inputs": [f"{_key(cid)}.{prop}" for kind, cid, prop in deps if kind == "input"],
                "state": [f"{_key(cid)}.{prop}" for kind, cid, prop in deps if kind == "state"],
            }
        )
    return sorted(record, key=lambda r: json.dumps(r, sort_keys=True))


# ---------------------------------------------------------------------------
# The contract, held against the real app.
# ---------------------------------------------------------------------------


@pytest.fixture(scope="module")
def dash_app(app_module):
    assert app_module.app.callback_map, "no callbacks registered at all -- registration failed"
    return app_module.app


def test_the_number_of_registered_callbacks_is_pinned(dash_app):
    count = len(dash_app.callback_map)
    assert count == EXPECTED_CALLBACK_COUNT, (
        f"{count} callbacks are registered, {EXPECTED_CALLBACK_COUNT} expected. "
        "A lower count means a register_*_callbacks call failed or a callback was "
        "lost in a move (check the [HEALTH] lines at startup); a higher one means "
        "one was registered twice or added. If the change is deliberate, update "
        "EXPECTED_CALLBACK_COUNT and the golden record together."
    )
    # Dash keeps a second list it sends to the browser; the two must agree, or
    # a callback exists server-side that the front end never learns about.
    assert len(dash_app._callback_list) == count


def test_every_callback_dependency_is_a_real_property_of_a_real_component(dash_app):
    problems = wiring_problems(dash_app.layout, dash_app.callback_map)
    assert not problems, "callbacks wired to ids or properties that do not exist:\n" + "\n".join(
        problems
    )


def test_no_output_is_claimed_twice_without_allow_duplicate(dash_app):
    conflicts = conflicting_outputs(dash_app.callback_map)
    assert not conflicts, (
        f"outputs owned by several callbacks without allow_duplicate=True: {conflicts}. "
        "Dash rejects these in the browser and none of the callbacks updates the output."
    )


def test_every_callback_function_accepts_its_inputs_and_states(dash_app):
    problems = arity_mismatches(dash_app.callback_map)
    assert not problems, "callbacks that raise TypeError on first fire:\n" + "\n".join(problems)


def test_the_auto_lab_wiring_the_old_self_test_checked_is_registered(dash_app):
    present = {
        (kind, _key(cid), prop)
        for entry in dash_app.callback_map.values()
        for kind, cid, prop in _dependencies(entry)
    }
    missing = [dep for dep in REQUIRED_WIRING if dep not in present]
    assert not missing, (
        f"no registered callback has these (kind, id, property) dependencies: {missing}"
    )


def test_the_full_callback_wiring_matches_the_golden_record(dash_app, golden):
    """A move of callbacks between modules must leave this record untouched.

    If you changed wiring on purpose, regenerate with REEQUITY_UPDATE_GOLDEN=1
    and review the diff of tests/golden/callback_wiring.json line by line.
    """
    golden("callback_wiring", wiring_record(dash_app.callback_map))


# ---------------------------------------------------------------------------
# Each detector, proven on a synthetic app, so a detector that silently stops
# detecting cannot hide behind a clean real app.
# ---------------------------------------------------------------------------


def _synthetic_app(*, prop="children", dup_flag=True, extra_state=False, button_id="go"):
    from dash import Dash, Input, Output, State, html

    app = Dash(__name__)
    app.layout = html.Div(
        [
            html.Button(id="go"),
            html.Div(id="out"),
            html.Div(id="note", **{"data-role": "note"}),
            html.Button(id={"type": "row", "index": 1}),
        ]
    )
    states = [State("note", "children")] + ([State("note", "title")] if extra_state else [])

    @app.callback(Output("out", prop), Input(button_id, "n_clicks"), *states)
    def primary(_n, _note):
        return ""

    @app.callback(
        Output("out", "children", allow_duplicate=dup_flag),
        Output("note", "data-role"),
        Input({"type": "row", "index": 1}, "n_clicks"),
        prevent_initial_call=True,
    )
    def secondary(_n, *_rest):
        return "", ""

    return app


def test_detectors_pass_a_correctly_wired_app():
    app = _synthetic_app()
    assert wiring_problems(app.layout, app.callback_map) == []
    assert conflicting_outputs(app.callback_map) == {}
    assert arity_mismatches(app.callback_map) == []


def test_a_property_the_component_does_not_have_is_reported():
    app = _synthetic_app(prop="chilldren")
    problems = wiring_problems(app.layout, app.callback_map)
    assert len(problems) == 1 and "out.chilldren" in problems[0] and "primary" in problems[0]


def test_an_id_missing_from_the_layout_is_reported():
    app = _synthetic_app(button_id="go-renamed")
    problems = wiring_problems(app.layout, app.callback_map)
    assert problems == ["primary: input id 'go-renamed' is not in the layout"]


def test_an_output_claimed_twice_without_allow_duplicate_is_reported():
    app = _synthetic_app(dup_flag=False)
    assert conflicting_outputs(app.callback_map) == {"out.children": ["primary", "secondary"]}


def test_a_state_without_a_parameter_is_reported():
    app = _synthetic_app(extra_state=True)
    problems = arity_mismatches(app.callback_map)
    assert len(problems) == 1 and problems[0].startswith("primary: Dash supplies 3 positional args")
