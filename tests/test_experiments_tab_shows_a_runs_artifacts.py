"""The Experiments tab opens a run and shows the artifacts THAT run produced.

bd ReEquity-3d0.6: the Data Library and Experiments tabs were two views of one
research output, with no way to get from a run to its files. These tests drive
the merged tab's own registered callbacks - master list, detail pane, preview
and the All artifacts run filter - against a throwaway checkout holding a real
Auto Lab Theme run, catalogued by a real scan.
"""

from __future__ import annotations

import dash
import pytest
from theme_run_support import temp_live_root, theme_config

from services.data_catalog.data_library_queries import ensure_catalog, query_artifacts
from services.data_catalog.scanner import scan_data_folder
from services.experiments.callbacks import register_experiments_callbacks
from services.experiments.queries import run_key
from services.experiments.ui import build_experiments_layout


def _callback(app: dash.Dash, output_fragment: str):
    matches = [spec["callback"] for key, spec in app.callback_map.items() if output_fragment in key]
    assert len(matches) == 1, f"{output_fragment}: {len(matches)} callbacks"
    return matches[0].__wrapped__


def _texts(node):
    if isinstance(node, str):
        yield node
        return
    children = getattr(node, "children", None)
    if isinstance(children, (list, tuple)):
        for child in children:
            yield from _texts(child)
    elif children is not None:
        yield from _texts(children)


@pytest.fixture
def checkout(tmp_path):
    from services.ai.auto_lab_orchestrator.theme_runner import run_theme

    live = temp_live_root(tmp_path)
    result = run_theme(theme_config(live, ["AMD", "NVDA"], theme="AI semis"))
    (live / "data" / "reports").mkdir(parents=True)
    (live / "data" / "reports" / "loose_note.md").write_text("# not from a run\n", encoding="utf-8")
    scan_data_folder(live, store=ensure_catalog(live))
    return live, result


@pytest.fixture
def app():
    app = dash.Dash(__name__, suppress_callback_exceptions=True)
    app.layout = build_experiments_layout()
    register_experiments_callbacks(app)
    return app


def test_the_master_list_lists_the_theme_run(app, checkout):
    live, result = checkout
    refresh = _callback(app, "experiments-run-table.children")

    status, counts, table, options, selected, _statuses = refresh(
        0, "experiment", "", "", "", None, None, 100, None, str(live.parent), None
    )

    assert [option["value"] for option in options] == [run_key("experiment", result.run_id)]
    assert selected == run_key("experiment", result.run_id)
    assert "auto_lab_theme" in list(_texts(table))
    # The health panel counts artifacts tied to a run, which is the point.
    assert "Artifacts Tied To A Run" in list(_texts(counts))


def test_the_master_list_filters(app, checkout):
    live, _ = checkout
    refresh = _callback(app, "experiments-run-table.children")

    *_, options, _selected, _statuses = refresh(
        0, "strategy", "", "no such strategy", "", None, None, 100, None, str(live.parent), None
    )
    assert options == []

    *_, options, _selected, _statuses = refresh(
        0, "", "", "", "", "1999-01-01", "1999-12-31", 100, None, str(live.parent), None
    )
    assert options == [], "the date filter let rows from another year through"


def test_the_detail_pane_shows_the_run_artifacts_and_previews_them(app, checkout):
    live, result = checkout
    detail = _callback(app, "experiments-run-detail.children")
    preview = _callback(app, "experiments-run-artifact-preview.children")

    pane, options, first, table = detail(run_key("experiment", result.run_id), str(live.parent))

    labels = " ".join(option["label"] for option in options)
    for name in ("theme_report.json", "theme_report.md", f"{result.run_id}_feedback.md"):
        assert name in labels, labels
    assert "loose_note.md" not in labels, "a file from no run was attached to this run"
    assert first and table is not None
    assert result.run_id in " ".join(_texts(pane))

    md = next(o["value"] for o in options if o["label"].split(" | ")[1] == "theme_report.md")
    # The Data Library's own renderer, reused: Markdown preview header.
    assert "theme_report.md" in preview(md, str(live.parent))


def test_an_unknown_selection_shows_an_empty_pane(app, checkout):
    live, _ = checkout
    detail = _callback(app, "experiments-run-detail.children")
    _pane, options, first, table = detail(None, str(live.parent))
    assert options == [] and first is None and table is None


def test_all_artifacts_can_show_only_files_not_tied_to_a_run(checkout):
    live, _ = checkout
    loose = {item["file_name"] for item in query_artifacts(live_root=live, run_filter="unattached")}
    tied = {item["file_name"] for item in query_artifacts(live_root=live, run_filter="attached")}
    everything = {item["file_name"] for item in query_artifacts(live_root=live)}

    assert "loose_note.md" in loose and "loose_note.md" not in tied
    assert "theme_report.md" in tied and "theme_report.md" not in loose
    assert loose | tied == everything


def test_the_all_artifacts_view_keeps_the_catalog_filters(app, checkout):
    live, _ = checkout
    refresh = _callback(app, "data-library-results-table.children")
    preview = _callback(app, "data-library-preview.children")

    status, options, first, _types, _exts, _table = refresh(
        0, None, "", "md", "unattached", "", 100, "artifacts", str(live.parent)
    )
    labels = [option["label"] for option in options]
    assert len(labels) == 1 and "loose_note.md" in labels[0], labels
    assert "Showing 1 artifacts" in status
    assert "loose_note.md" in preview(first, str(live.parent))
