"""The Newsroom's macro panel is "Macro Overlay", under exactly one name.

Three live subsystems once had names that differed only by word order:
``research_autolab``, ``auto_lab_orchestrator`` and ``research_loop``. The
Research Loop was folded into Auto Lab and deleted (bd ReEquity-3d0.7). Of the
two that remained, ``auto_lab_orchestrator`` is the strategy research engine
behind the "AI Auto Lab" tab and keeps its name; the other -- a different
feature entirely, the Newsroom panel that refreshes FRED macro series and runs
a baseline strategy suite against a macro-filtered one -- was renamed to
Macro Overlay (bd ReEquity-1lg).

The rename had to be total. AGENTS.md rule 6 is that two names for one concept
is a bug, not a migration, so this file asserts the old package and the old UI
module leave no importable code behind, and that the rendered Newsroom carries
the new component ids and none of the old ones.

The "gone" check goes through ``deleted_code.importable_code_remains`` rather
than ``importlib.util.find_spec(...) is None``: a leftover gitignored
``__pycache__/`` makes ``find_spec`` return a namespace spec for a package
whose source is gone, so the obvious guard fails on the owner's checkout and
passes in every fresh worktree (bd ReEquity-88o).
"""

from __future__ import annotations

from deleted_code import importable_code_remains

from ui.macro_overlay_ui import build_macro_overlay_panel
from ui.newsroom_ui import build_newsroom_tab

GONE = (
    "services.ai.research_autolab",
    "services.ai.research_autolab.ui_callbacks",
    "ui.research_autolab_ui",
)

# Every component id the Macro Overlay panel declares. The old ids were the
# bare ``autolab-*`` namespace, which COLLIDED with the Auto Lab tab's own
# ``autolab-*`` CSS classes and, for ``autolab-status`` and ``autolab-symbols``,
# with real Auto Lab component ids in the same single-window layout.
MACRO_OVERLAY_IDS = {
    "macro-overlay-bars-dir",
    "macro-overlay-macro-dir",
    "macro-overlay-symbols",
    "macro-overlay-series-ids",
    "macro-overlay-refresh-macro",
    "macro-overlay-run-comparison",
    "macro-overlay-clear",
    "macro-overlay-status",
    "macro-overlay-artifacts",
    "macro-overlay-top-table",
    "macro-overlay-summary",
    "macro-overlay-last-results",
}


def _walk(component):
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
        if children is not None:
            stack.append(children)


def _ids(component) -> set[str]:
    found = set()
    for item in _walk(component):
        cid = getattr(item, "id", None)
        if isinstance(cid, str):
            found.add(cid)
    return found


def _class_names(component) -> set[str]:
    found: set[str] = set()
    for item in _walk(component):
        value = getattr(item, "className", None)
        if isinstance(value, str):
            found.update(value.split())
    return found


def test_the_old_package_and_ui_module_leave_no_importable_code():
    still_here = [name for name in GONE if importable_code_remains(name)]
    assert not still_here, (
        f"research_autolab was renamed to macro_overlay, but these still import: {still_here}. "
        "A compatibility shim under the old name is AGENTS.md rule 6, not a migration step."
    )


def test_the_macro_overlay_panel_declares_the_new_ids():
    assert MACRO_OVERLAY_IDS <= _ids(build_macro_overlay_panel())


def test_the_newsroom_layout_carries_macro_overlay_and_no_autolab_ids():
    layout = build_newsroom_tab()
    ids = _ids(layout)

    assert MACRO_OVERLAY_IDS <= ids, (
        "the Macro Overlay panel is not in the rendered Newsroom: "
        f"missing {sorted(MACRO_OVERLAY_IDS - ids)}"
    )

    stale = sorted(cid for cid in ids if cid.startswith("autolab-"))
    assert not stale, f"old Macro Overlay component ids survive in the Newsroom: {stale}"

    stale_classes = sorted(
        name
        for name in _class_names(layout)
        if name.startswith("research-autolab-") or name == "newsroom-autolab-panel"
    )
    assert not stale_classes, f"old Macro Overlay CSS classes survive: {stale_classes}"
