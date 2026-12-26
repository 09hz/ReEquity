"""The Auto Lab tab builds a valid layout with its review and progress controls.

Built from ``ui.auto_lab_ui`` directly. Whether each id is wired to a callback
is enforced separately against the mounted app by
test_layout_ids_match_callback_ids.py.
"""

from __future__ import annotations

from collections import Counter

import pytest
from dash._validate import validate_layout
from dash.development.base_component import Component

from ui.auto_lab_ui import build_auto_lab_progress_children, build_auto_lab_tab

REVIEW_IDS = {
    "main-autolab-paper-review-store",
    "main-autolab-paper-review-candidate",
    "main-autolab-paper-review-preview",
    "main-autolab-review-max-position",
    "main-autolab-review-max-daily-loss",
    "main-autolab-review-max-drawdown",
    "main-autolab-review-max-orders",
    "main-autolab-review-activate",
    "main-autolab-review-deactivate",
    "main-autolab-paper-review-status",
}

PROGRESS_IDS = {
    "main-autolab-job-store",
    "main-autolab-discovery-store",
    "main-autolab-capital-store",
    "main-autolab-universe-progress",
    "main-autolab-walk-forward-progress",
}


def _components(root):
    stack = [root]
    while stack:
        item = stack.pop()
        if isinstance(item, (list, tuple)):
            stack.extend(item)
        elif isinstance(item, Component):
            yield item
            for prop in item._prop_names:
                value = getattr(item, prop, None)
                if isinstance(value, (Component, list, tuple)):
                    stack.append(value)


def _ids(root):
    return [c.id for c in _components(root) if getattr(c, "id", None) is not None]


@pytest.fixture(scope="module")
def layout():
    return build_auto_lab_tab()


@pytest.fixture(scope="module")
def by_id(layout):
    return {c.id: c for c in _components(layout) if isinstance(getattr(c, "id", None), str)}


def test_the_layout_passes_dash_validation(layout):
    validate_layout(layout, layout)


def test_no_component_id_is_used_twice(layout):
    duplicates = {cid: n for cid, n in Counter(map(str, _ids(layout))).items() if n > 1}
    assert not duplicates, f"Duplicate Auto Lab component IDs: {duplicates}"


@pytest.mark.parametrize("label", ["Universe Auto Lab", "Walk-Forward Validation"])
def test_progress_panels_do_not_carry_market_memory_ids(label):
    memory_ids = [
        cid
        for cid in _ids(build_auto_lab_progress_children(label))
        if str(cid).startswith("main-autolab-memory-")
    ]
    assert not memory_ids, f"{label} progress children contain Market Memory IDs: {memory_ids}"


def test_the_paper_review_and_progress_controls_are_present(by_id):
    assert REVIEW_IDS <= by_id.keys(), sorted(REVIEW_IDS - by_id.keys())
    assert PROGRESS_IDS <= by_id.keys(), sorted(PROGRESS_IDS - by_id.keys())


def test_the_paper_review_selection_lives_only_for_the_browser_session(by_id):
    assert by_id["main-autolab-paper-review-store"].storage_type == "session"


@pytest.mark.parametrize(
    ("component_id", "default"),
    [
        ("main-autolab-review-max-position", 20),
        ("main-autolab-review-max-daily-loss", 2),
        ("main-autolab-review-max-drawdown", 10),
        ("main-autolab-review-max-orders", 10),
    ],
)
def test_paper_review_risk_limits_have_conservative_defaults(by_id, component_id, default):
    assert by_id[component_id].value == default
