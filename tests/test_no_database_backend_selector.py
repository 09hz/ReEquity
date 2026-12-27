"""There is no database backend selector (bd ReEquity-r8i).

PostgreSQL was removed in bd ReEquity-vn8, which left a "choice" with one
option at every edge: two "SQLite"-only dropdowns, a ``--backend {sqlite}`` flag
on five CLIs, and ``backend=`` / ``preferred_backend=`` parameters routed
through a validator that rejected everything but sqlite. A selector with one
value is not configuration; it is the place the next parallel implementation
gets attached (AGENTS.md rule 6). This pins that it stays gone.

Behavioural, not textual: the layout is built, the CLIs are run, and the
functions are called.

What is NOT a selector and is kept: ``db_ingestion_runs.backend``,
``db_ingested_artifacts.ingested_backend`` (recorded data) and the "Backend:
sqlite" status lines that report where data lives.
"""

from __future__ import annotations

import inspect
import sys
from dataclasses import fields

import pytest

REMOVED_CONTROL_IDS = ("quant-dashboard-native-backend", "research-loop-backend")


def _ids(component) -> set[str]:
    found: set[str] = set()
    stack = [component]
    while stack:
        node = stack.pop()
        if isinstance(node, (list, tuple)):
            stack.extend(node)
            continue
        identifier = getattr(node, "id", None)
        if isinstance(identifier, str):
            found.add(identifier)
        children = getattr(node, "children", None)
        if children is not None and not isinstance(children, str):
            stack.append(children)
    return found


def test_the_experiments_page_has_no_backend_dropdown() -> None:
    from services.quant_dashboard.ui import build_quant_dashboard_layout
    from ui.auto_lab_ui import build_theme_run_card

    ids = _ids([build_quant_dashboard_layout(), build_theme_run_card()])
    assert "quant-dashboard-native-refresh" in ids, "the page did not build"
    assert "main-autolab-run-theme" in ids, "the Theme run card did not build"
    assert not ids & set(REMOVED_CONTROL_IDS)


def test_no_callback_reads_a_backend_control() -> None:
    """Every Input/State in the app's callback map, so a re-added wire fails too."""
    from dash import Dash

    from services.quant_dashboard.callbacks import register_quant_dashboard_callbacks
    from ui.auto_lab_ui import register_theme_run_callbacks

    app = Dash(__name__, suppress_callback_exceptions=True)
    register_quant_dashboard_callbacks(app)
    register_theme_run_callbacks(app)

    wired = {
        dependency["id"]
        for callback in app.callback_map.values()
        for dependency in [*callback.get("inputs", []), *callback.get("state", [])]
    }
    assert "quant-dashboard-native-refresh" in wired, "callbacks did not register"
    assert not wired & set(REMOVED_CONTROL_IDS)


CLI_MODULES = (
    "services.database.status",
    "services.quant_schema.status",
    "services.quant_schema.promote_artifacts",
    # "services.research_loop.orchestrator" was removed with the Research Loop
    # and its CLI (bd ReEquity-3d0.7); the Theme run that replaced it has no CLI.
    "services.data_catalog.ingest_to_database",
)


@pytest.mark.parametrize("module_name", CLI_MODULES)
def test_no_cli_accepts_a_backend_flag(module_name, monkeypatch, tmp_path, capsys) -> None:
    """argparse rejects the flag (exit 2) before the command does any work."""
    import importlib

    main = importlib.import_module(module_name).main
    monkeypatch.setattr(sys, "argv", ["prog", "--repo-root", str(tmp_path), "--backend", "sqlite"])
    with pytest.raises(SystemExit) as excinfo:
        main()
    assert excinfo.value.code == 2
    assert "unrecognized arguments: --backend" in capsys.readouterr().err


def _parameters(function) -> set[str]:
    return set(inspect.signature(function).parameters)


def test_no_function_takes_a_backend_argument() -> None:
    from services.data_catalog.database_ingestion import ingest_catalog_to_database
    from services.database.config import load_database_config
    from services.quant_dashboard.queries import load_quant_dashboard
    from services.quant_schema.capture_api import capture_research_run
    from services.quant_schema.promote_artifacts import promote_managed_artifacts
    from services.quant_schema.result_capture import capture_research_result

    for function in (
        load_database_config,
        load_quant_dashboard,
        ingest_catalog_to_database,
        capture_research_result,
        capture_research_run,
        promote_managed_artifacts,
    ):
        taken = _parameters(function) & {"backend", "preferred_backend"}
        assert not taken, f"{function.__module__}.{function.__name__} takes {sorted(taken)} again"


def test_the_validator_for_a_one_value_choice_is_gone() -> None:
    import services.database.config as config

    assert not hasattr(config, "require_sqlite")


def test_no_result_type_carries_a_backend_choice() -> None:
    from services.ai.auto_lab_orchestrator.theme_models import ThemeRunConfig
    from services.quant_schema.result_capture import CaptureResult

    assert "backend" not in {field.name for field in fields(ThemeRunConfig)}
    assert "quant_backend" not in {field.name for field in fields(CaptureResult)}


def test_the_dashboard_still_reports_sqlite(tmp_path, monkeypatch) -> None:
    """Removing the selector must not remove the status line that reports storage."""
    from services.quant_dashboard.queries import load_quant_dashboard

    monkeypatch.delenv("ALGOTRADER_SQLITE_DB_PATH", raising=False)
    payload = load_quant_dashboard(repo_root=tmp_path, limit=5)
    assert payload.backend == "sqlite"
