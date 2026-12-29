"""Scroll boxes are sized to the viewport and never nest; wide tables fit.

bd ReEquity-3d0.9, defects D4/D5, measured in real Firefox against a copy of
the owner's catalog at 1440px before the fix:

* Table and list boxes had fixed pixel heights (460px, 360px) inside pages
  that also scroll - the "double scroll".
* The Experiments run table measured 2615px wide inside a 1388px card: every
  cell was ``nowrap``, so run ids and summaries set the column widths. It also
  sat in TWO scroll boxes, its own card inside ``#experiments-run-table``.
* Auto Lab's report path list was a ``<pre>`` 1545px wide in a 1388px box, and
  its four report/script documents (1,000-5,700px each) made the screen
  11 screens long.

Python cannot scroll, but it can read the stylesheet and the layout, which is
where every one of these came from.
"""

from __future__ import annotations

import pytest
from stylesheet import css_rules, declarations, resolve, root_tokens

pytestmark = pytest.mark.smoke


@pytest.fixture(scope="module")
def rules():
    return css_rules()


def test_no_scroll_box_has_a_fixed_pixel_height(rules) -> None:
    tokens = root_tokens(rules)
    fixed = []
    checked = 0
    for media, selectors, decls in rules:
        if "max-height" not in decls:
            continue
        value = resolve(decls["max-height"], tokens)
        if value == "none":
            continue
        checked += 1
        if "px" in value or "vh" not in value:
            fixed.append(f"{media or 'all'} {', '.join(selectors)}: max-height {value}")
    assert checked >= 4, "found almost no max-height rules; the parser is not reading the sheet"
    assert not fixed, (
        "a fixed-height box inside a scrolling page is a double scroll; size it "
        "to the viewport (--table-box-max / --list-box-max):\n  " + "\n  ".join(fixed)
    )


def test_run_table_is_scrolled_by_one_box_only(rules) -> None:
    from services.experiments.ui import build_experiments_layout, render_run_table

    holder = None
    stack = [build_experiments_layout()]
    while stack:
        node = stack.pop()
        if isinstance(node, (list, tuple)):
            stack.extend(node)
            continue
        if getattr(node, "id", None) == "experiments-run-table":
            holder = node
            break
        children = getattr(node, "children", None)
        if children is not None:
            stack.append(children)
    assert holder is not None
    assert "data-library-results" in holder.className.split()

    card = render_run_table([{"key": "k", "run_id": "r", "summary": "s"}])
    assert "experiments-table-card" in card.className.split()

    outer = declarations(rules, ".data-library-results")
    assert outer.get("overflow") == "auto", "#experiments-run-table is the scroll box"
    inner = declarations(rules, ".data-library-results > .experiments-table-card")
    assert inner.get("overflow") == "visible" and inner.get("max-height") == "none", (
        "the run table's card sits inside #experiments-run-table; if it scrolls too, "
        "the table is a scroll box inside a scroll box"
    )
    for media, selectors, decls in rules:
        if ".experiments-table-card" in selectors:
            assert decls.get("overflow", "visible") == "visible", (
                f"{media or 'all'}: .experiments-table-card must not become a scroller"
            )


def test_run_table_wraps_long_cells_and_keeps_short_ones_on_a_line(rules) -> None:
    from services.experiments.ui import RUN_TABLE_FIXED_COLUMNS, render_run_table

    run = {
        "key": "k",
        "created_at": "2026-11-28T22:05:38+00:00",
        "kind_label": "Strategy",
        "run_id": "strat_f58f06c5ae42b8a22e7fd4ec",
        "status": "captured",
        "module": "walk_forward",
        "summary": "strategy_family=walk_forward",
    }
    table = render_run_table([run]).children
    header = [th.children for th in table.children[0].children.children]
    cells = table.children[1].children[0].children
    by_title = dict(zip(header, cells, strict=True))
    for title, key in (("Created", "created_at"), ("Kind", "kind_label"), ("Status", "status")):
        assert key in RUN_TABLE_FIXED_COLUMNS
        assert by_title[title].className == "experiments-cell-fixed", title
    for title in ("Run", "Strategy", "Summary"):
        assert not by_title[title].className, f"{title} must be allowed to wrap"

    wrap = declarations(rules, ".experiments-run-table td")
    assert wrap.get("white-space") == "normal" and wrap.get("overflow-wrap") == "anywhere", (
        "nowrap run-table cells measured a 2615px table in a 1388px card"
    )
    fixed = declarations(rules, ".experiments-run-table td.experiments-cell-fixed")
    assert fixed.get("white-space") == "nowrap"
    narrow = [
        decls.get("min-width")
        for media, selectors, decls in rules
        if "760px" in media and ".experiments-run-table .experiments-table" in selectors
    ]
    assert narrow and narrow[-1] != "var(--table-wide-min)", (
        "at 760px the run table scrolls sideways anyway; at its 980px floor the "
        "wrapping columns were squeezed to 58px and rows averaged 206px"
    )
    fields = declarations(rules, ".experiments-field-table td")
    assert fields.get("white-space") == "normal", (
        "the run detail's field table measured 1177px in a 1152px panel at 1200"
    )


def test_auto_lab_documents_wrap_and_are_viewport_panes(rules) -> None:
    paths = declarations(rules, ".autolab-path-box")
    assert paths.get("white-space") == "pre-wrap", (
        "a <pre> ignores overflow-wrap unless white-space wraps: the path list "
        "measured 1545px in a 1388px box"
    )
    pane = declarations(rules, ".autolab-report-card .autolab-markdown")
    assert pane.get("max-height") == "var(--table-box-max)" and pane.get("overflow") == "auto"
    cells = declarations(rules, ".autolab-markdown td")
    assert cells.get("overflow-wrap") == "anywhere", "report tables measured 948px in 690px"
