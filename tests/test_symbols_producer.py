"""The capture path is the producer of the ``symbols`` table (bd ReEquity-e9s.1).

Every test runs against a fake repo root under tmp_path, so the SQLite database
and the optional reference CSV are both throwaway.
"""
from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest

from services.ai.auto_lab_orchestrator.universe_reporter import build_universe_payload
from services.ai.auto_lab_orchestrator.walk_forward_reporter import build_walk_forward_payload
from services.quant_schema.capture_api import capture_research_run
from services.quant_schema.symbol_reference import REFERENCE_RELATIVE_PATH


@pytest.fixture
def fake_repo(tmp_path: Path, monkeypatch) -> Path:
    (tmp_path / "Live").mkdir()
    (tmp_path / "Live" / "app.py").write_text("# marker for repo_root()\n")
    monkeypatch.setenv("ALGOTRADER_ENABLE_QUANT_WIRING", "1")
    monkeypatch.setenv("ALGOTRADER_ENABLE_DIRECT_PRODUCER_WIRING", "1")
    for name in ("ALGOTRADER_DB_BACKEND", "ALGOTRADER_DB_PASSWORD", "ALGOTRADER_DATABASE_URL",
                 "ALGOTRADER_SQLITE_DB_PATH"):
        monkeypatch.delenv(name, raising=False)
    return tmp_path


def _write_reference(repo: Path, text: str) -> None:
    path = repo / REFERENCE_RELATIVE_PATH
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def _capture(repo: Path, payload: dict, category: str = "strategy"):
    result = capture_research_run(
        category=category,
        payload=payload,
        reason="pytest symbols producer",
        source="tests.test_symbols_producer",
        repo_root=repo,
        preferred_backend="sqlite",
    )
    assert result is not None and result.status == "captured", result
    return result


def _rows(repo: Path) -> list[dict]:
    database = repo / "Live" / "data" / "catalog" / "data_catalog.sqlite"
    with sqlite3.connect(database) as conn:
        conn.row_factory = sqlite3.Row
        return [dict(r) for r in conn.execute("SELECT * FROM symbols ORDER BY symbol")]


def test_without_the_reference_file_the_symbol_is_recorded_unenriched(fake_repo):
    _capture(fake_repo, {"symbol": "amd"})

    (row,) = _rows(fake_repo)
    assert row["symbol"] == "AMD"
    assert row["name"] is None
    assert row["exchange"] is None


def test_a_repeat_capture_with_no_reference_file_still_leaves_the_name_absent(fake_repo):
    """Absent must stay absent, however many times the symbol is seen.

    The first insert asserting ``name is None`` says nothing about the UPDATE
    branch, which is where a plausible-looking fallback hides: COALESCE down to
    the ticker itself would make every unenriched symbol report a name equal to
    its symbol, and a ticker echoed into the name column reads as a real company
    name to everything downstream. Found by mutation -- blanking nothing and
    adding ``symbols.symbol`` as a third COALESCE arm passed all twenty-two of
    the tests written with the feature.
    """
    _capture(fake_repo, {"symbol": "AMD"})
    _capture(fake_repo, {"symbol": "AMD"})

    (row,) = _rows(fake_repo)
    assert row["name"] is None, "an unknown name must be absent, not the ticker"
    assert row["exchange"] is None


def test_second_capture_updates_the_one_row(fake_repo):
    _capture(fake_repo, {"symbol": "AMD"})
    (first,) = _rows(fake_repo)
    _write_reference(fake_repo, "symbol,name\nAMD,Advanced Micro Devices\n")
    _capture(fake_repo, {"symbol": "AMD"})

    (second,) = _rows(fake_repo)
    assert second["name"] == "Advanced Micro Devices"
    assert second["created_at"] == first["created_at"]
    assert second["updated_at"] > first["updated_at"]


def test_losing_the_reference_file_does_not_erase_enrichment(fake_repo):
    _write_reference(fake_repo, "symbol,name,exchange\nAMD,Advanced Micro Devices,NASDAQ\n")
    _capture(fake_repo, {"symbol": "AMD"})
    (fake_repo / REFERENCE_RELATIVE_PATH).unlink()
    _capture(fake_repo, {"symbol": "AMD"})

    (row,) = _rows(fake_repo)
    assert (row["name"], row["exchange"]) == ("Advanced Micro Devices", "NASDAQ")


@pytest.mark.parametrize("delimiter", [",", ";"])
def test_name_and_exchange_come_from_the_reference_file(fake_repo, delimiter):
    lines = [("symbol", "name", "exchange"), ("AMD", "Advanced Micro Devices", "NASDAQ"),
             ("IBM", "International Business Machines", "NYSE")]
    _write_reference(fake_repo, "".join(delimiter.join(line) + "\n" for line in lines))
    _capture(fake_repo, {"symbol": "AMD"})

    (row,) = _rows(fake_repo)
    assert (row["name"], row["exchange"]) == ("Advanced Micro Devices", "NASDAQ")


def test_symbol_missing_from_the_reference_file_is_recorded_unenriched(fake_repo):
    _write_reference(fake_repo, "symbol,name\nIBM,International Business Machines\n")
    _capture(fake_repo, {"symbol": "AMD"})

    (row,) = _rows(fake_repo)
    assert (row["symbol"], row["name"], row["exchange"]) == ("AMD", None, None)


def test_unreadable_reference_file_does_not_block_the_capture(fake_repo, monkeypatch):
    def boom(path):
        raise RuntimeError("broken reference file")

    monkeypatch.setattr("services.quant_schema.symbol_reference.sniff_dialect", boom)
    _write_reference(fake_repo, "symbol,name\nAMD,Advanced Micro Devices\n")
    _capture(fake_repo, {"symbol": "AMD"})

    (row,) = _rows(fake_repo)
    assert (row["symbol"], row["name"]) == ("AMD", None)


@pytest.mark.parametrize(
    "category,build,run_id_key",
    [
        ("universe", build_universe_payload, "universe_run_id"),
        ("walk_forward", build_walk_forward_payload, "walk_forward_run_id"),
    ],
)
def test_auto_lab_payloads_record_each_symbol_that_was_analysed(
    fake_repo, category, build, run_id_key
):
    """Built by the runners' own payload builders, which have no top-level symbol."""
    payload = build(
        symbols=["AMD", "NVDA", "ZZZZ"],
        settings={},
        symbol_results=[
            {"symbol": "AMD", "status": "ok"},
            {"symbol": "NVDA", "status": "ok"},
            {"symbol": "ZZZZ", "status": "error"},
        ],
        **{run_id_key: "TEST-RUN"},
    )
    _capture(fake_repo, payload, category=category)

    assert [r["symbol"] for r in _rows(fake_repo)] == ["AMD", "NVDA"]


@pytest.mark.parametrize(
    "value", ["", "   ", "N/A", "None", "MULTI", "AMD,NVDA", "my AMD run", "TOOLONGX", "123", 7]
)
def test_malformed_symbol_creates_no_row(fake_repo, value):
    _capture(fake_repo, {"symbol": value})

    assert _rows(fake_repo) == []


def test_free_text_context_creates_no_row(fake_repo):
    _capture(fake_repo, {"name": "home momentum sweep"})

    assert _rows(fake_repo) == []


@pytest.mark.parametrize("ticker", ["AI", "BRK.B"])
def test_real_tickers_are_kept_whole(fake_repo, ticker):
    _capture(fake_repo, {"symbol": ticker})

    assert [r["symbol"] for r in _rows(fake_repo)] == [ticker]
