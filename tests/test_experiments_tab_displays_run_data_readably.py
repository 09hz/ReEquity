"""The Experiments tab shows run data as data, not as formatting debris.

bd ReEquity-3x0 (UI audit 2026-12-29, H2 / M4):

* the artifact table's Symbol column rendered a literal "``" in every row,
  because an empty value was wrapped in an inline code span;
* the runs table led with Evaluation - blank for almost every run - and
  printed ``created_at`` as a raw microsecond ISO string;
* the Symbols tile counted the catalog's ``symbols`` table, which the run
  path never fills, so it read 0 beside runs on AMD and NVDA.

Everything is built from a small synthetic catalog in ``tmp_path``.
"""

from __future__ import annotations

import sqlite3
from pathlib import Path

import dash
import pytest

from services.data_catalog.data_library_queries import (
    EMPTY_CELL,
    format_artifact_table_markdown,
)
from services.experiments.callbacks import register_experiments_callbacks
from services.experiments.queries import load_experiments
from services.experiments.ui import (
    build_experiments_layout,
    format_timestamp,
    render_run_table,
    tile_counts,
)


@pytest.fixture
def isolated_db_env(monkeypatch: pytest.MonkeyPatch) -> None:
    """Aim the catalog at the tmp_path repo, never at an ambient override."""
    monkeypatch.delenv("ALGOTRADER_SQLITE_DB_PATH", raising=False)
    monkeypatch.delenv("ALGOTRADER_DB_BACKEND", raising=False)
    monkeypatch.delenv("ALGOTRADER_DATABASE_URL", raising=False)


@pytest.fixture
def repo(tmp_path: Path, isolated_db_env: None) -> Path:
    """A catalog shaped like the owner's: empty ``symbols``, symbols in runs."""
    catalog = tmp_path / "Live" / "data" / "catalog" / "data_catalog.sqlite"
    catalog.parent.mkdir(parents=True)
    conn = sqlite3.connect(catalog)
    try:
        conn.executescript(
            """
            CREATE TABLE symbols (symbol TEXT PRIMARY KEY);
            CREATE TABLE experiment_runs (
                experiment_id TEXT, module TEXT, experiment_name TEXT,
                status TEXT, created_at TEXT);
            CREATE TABLE strategy_runs (
                strategy_run_id TEXT, experiment_id TEXT, strategy_name TEXT,
                symbol TEXT, status TEXT, created_at TEXT);
            CREATE TABLE backtest_runs (
                backtest_run_id TEXT, experiment_id TEXT, strategy_name TEXT,
                symbol TEXT, status TEXT, created_at TEXT);
            CREATE TABLE universe_runs (
                universe_run_id TEXT, experiment_id TEXT, universe_name TEXT,
                symbols_json TEXT, status TEXT, created_at TEXT);
            INSERT INTO experiment_runs VALUES
                ('exp_1', 'walk_forward', 'wf capture', 'captured',
                 '2026-11-28T22:05:38.626932+00:00');
            INSERT INTO strategy_runs VALUES
                ('strat_1', 'exp_1', 'sma', 'AMD', 'captured', '2026-11-28T22:04:57.798321+00:00'),
                ('strat_2', 'exp_1', 'sma', NULL, 'captured', '2026-11-28T16:16:01+00:00');
            INSERT INTO backtest_runs VALUES
                ('bt_1', 'exp_1', 'sma', 'NVDA', 'completed', '2026-11-28T16:16:01+00:00'),
                ('bt_2', 'exp_1', 'sma', 'AMD', 'completed', '2026-11-28T16:15:01+00:00');
            INSERT INTO universe_runs VALUES
                ('uni_1', 'exp_1', 'semis', '["AMD", "MU", "AAPL"]', 'completed',
                 '2026-11-28T16:12:49.613538+00:00');
            """
        )
        conn.commit()
    finally:
        conn.close()
    return tmp_path


def _texts(node):
    if isinstance(node, (str, int, float)):
        yield str(node)
        return
    children = getattr(node, "children", None)
    if isinstance(children, (list, tuple)):
        for child in children:
            yield from _texts(child)
    elif children is not None:
        yield from _texts(children)


def _find(node, type_name: str):
    if type(node).__name__ == type_name:
        yield node
    children = getattr(node, "children", None)
    if isinstance(children, (list, tuple)):
        for child in children:
            yield from _find(child, type_name)
    elif children is not None and not isinstance(children, str):
        yield from _find(children, type_name)


def _header_and_rows(table):
    header = [" ".join(_texts(th)) for th in _find(table, "Th")]
    rows = [[" ".join(_texts(td)) for td in tr.children] for tr in _find(table, "Tr")][1:]
    return header, rows


# -- Artifact table: Symbol column ------------------------------------------


def _markdown_cells(markdown: str) -> list[dict[str, str]]:
    lines = markdown.splitlines()
    header = [cell.strip() for cell in lines[0].strip("|").split("|")]
    return [
        dict(zip(header, (cell.strip() for cell in line.strip("|").split("|")), strict=True))
        for line in lines[2:]
    ]


def test_the_artifact_table_shows_the_symbol_or_a_dash_never_empty_backticks():
    markdown = format_artifact_table_markdown(
        [
            {
                "artifact_type": "auto_lab_result",
                "file_name": "a.md",
                "extension": "md",
                "size_bytes": 10,
                "symbol": "",
                "theme": "Auto lab",
                "run_id": "run_1",
            },
            {
                "artifact_type": "backtest_result",
                "file_name": "b.json",
                "extension": "json",
                "size_bytes": 20,
                "symbol": "AMD",
                "theme": None,
                "run_id": None,
            },
        ]
    )

    assert "``" not in markdown, markdown
    first, second = _markdown_cells(markdown)
    assert first["Symbol"] == EMPTY_CELL
    assert second["Symbol"] == "`AMD`"
    assert second["Theme"] == EMPTY_CELL and second["Run"] == EMPTY_CELL


# -- Runs table: column order and timestamps --------------------------------


def test_the_runs_table_leads_with_created_and_puts_evaluation_after_status():
    runs = [
        {
            "created_at": "2026-11-28T22:05:38.626932+00:00",
            "kind_label": "Strategy",
            "run_id": "strat_1",
            "symbol": "AMD",
            "strategy": "sma",
            "status": "captured",
            "evaluation_source": "proxy_fallback",
        },
        {
            "created_at": "2026-11-28T16:16:01+00:00",
            "kind_label": "Backtest",
            "run_id": "bt_1",
            "symbol": "NVDA",
            "strategy": "sma",
            "status": "completed",
        },
    ]

    header, rows = _header_and_rows(render_run_table(runs))

    assert header[0] == "Created", header
    assert header.index("Evaluation") == header.index("Status") + 1, header
    # The column is kept, not dropped: the proxy row still carries its badge.
    assert "proxy_fallback" in rows[0][header.index("Evaluation")]


def test_the_runs_table_shows_created_as_minutes_in_utc():
    runs = [
        {
            "created_at": "2026-11-28T22:05:38.626932+00:00",
            "kind_label": "Strategy",
            "run_id": "strat_1",
            "status": "captured",
        }
    ]

    header, rows = _header_and_rows(render_run_table(runs))

    assert rows[0][header.index("Created")] == "2026-11-28 22:05 UTC"


@pytest.mark.parametrize(
    ("raw", "shown"),
    [
        ("2026-11-28T22:05:38.626932+00:00", "2026-11-28 22:05 UTC"),
        ("2026-11-28T16:16:01+00:00", "2026-11-28 16:16 UTC"),
        ("2026-11-28T11:12:18-05:00", "2026-11-28 16:12 UTC"),
        ("2026-11-28T16:16:01Z", "2026-11-28 16:16 UTC"),
        ("2026-11-28T16:16:01", "2026-11-28 16:16"),
        ("2026-01-02", "2026-01-02"),
        ("not a date", "not a date"),
        ("", ""),
        (None, ""),
    ],
)
def test_format_timestamp(raw, shown):
    assert format_timestamp(raw) == shown


def test_runs_are_still_ordered_by_the_raw_timestamp(repo: Path):
    payload = load_experiments(repo_root=str(repo), limit=50)

    created = [run["created_at"] for run in payload.runs]
    assert created == sorted(created, reverse=True)
    assert created[0] == "2026-11-28T22:05:38.626932+00:00", "sort key must stay raw"


# -- Symbols tile -----------------------------------------------------------


def test_the_symbols_tile_counts_distinct_symbols_the_runs_reference(repo: Path):
    payload = load_experiments(repo_root=str(repo), limit=50)

    # AMD (strategy, backtest, universe), NVDA, MU, AAPL; the NULL symbol
    # and the empty symbols table add nothing.
    assert payload.counts["symbols"] == 0, "the per-table count stays honest"
    assert payload.run_symbol_count == 4, payload.errors
    assert tile_counts(payload.to_dict())["symbols"] == 4


def test_the_rendered_symbols_tile_reads_the_run_symbol_count(repo: Path):
    app = dash.Dash(__name__, suppress_callback_exceptions=True)
    app.layout = build_experiments_layout()
    register_experiments_callbacks(app)
    refresh = next(
        spec["callback"]
        for key, spec in app.callback_map.items()
        if "experiments-run-table.children" in key
    ).__wrapped__

    _status, counts, table, *_ = refresh(0, "", "", "", "", None, None, 100, None, str(repo), None)

    tiles = {
        " ".join(_texts(tile.children[0])): " ".join(_texts(tile.children[1]))
        for tile in _find(counts, "Div")
        if getattr(tile, "className", "") == "experiments-count-tile"
    }
    assert tiles["Symbols"] == "4", tiles
    header, rows = _header_and_rows(table)
    assert header[0] == "Created"
    assert rows[0][0] == "2026-11-28 22:05 UTC"


def test_the_symbols_tile_reads_not_created_without_run_tables(
    tmp_path: Path, isolated_db_env: None
):
    catalog = tmp_path / "Live" / "data" / "catalog" / "data_catalog.sqlite"
    catalog.parent.mkdir(parents=True)
    conn = sqlite3.connect(catalog)
    conn.execute("CREATE TABLE symbols (symbol TEXT PRIMARY KEY)")
    conn.commit()
    conn.close()

    payload = load_experiments(repo_root=str(tmp_path), limit=5)

    assert payload.run_symbol_count < 0, "no run tables must not read as 0 symbols"
