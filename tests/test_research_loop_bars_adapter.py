"""bars_adapter must hand the real engine something it can actually consume.

bd ReEquity-7ti.1 (defect D1) and bd ReEquity-7ti.6 (defect D4).

D1: ``build_engine_bars`` returned ``engine_input`` as a dict
``{symbol, timeframe, source_path, note, rows: [...]}``. ``BackTestEngine.run``
requires a pandas DataFrame — it calls ``bars.empty`` and then
``_clean_bars``, which raises ``ValueError`` for a missing open/high/low/close
column. So the one module whose documented job was to "normalize it into a form
that the adapter can hand to BackTestEngine.run"
(docs/research_loop_bars_adapter.md) produced a shape the engine could not take.

D4: when no CSV was found for the symbol it silently returned 250 rows of
seeded random walk with ``note='synthetic_fallback'``, and the adapter labelled
the resulting backtest ``evaluation_source='real_backtest_engine_adapter'`` with
``data_quality`` 0.94 — the project's highest confidence rating, on invented
prices. Measured against the real repo root for AMD, synthetic was the DEFAULT
outcome, not an edge case.

These tests use ``tmp_path`` as the repo root rather than the real one, both to
stay offline and so the CSV-discovery assertions do not depend on whatever
happens to be sitting in Live/data/ on this machine.
"""
from __future__ import annotations

import pandas as pd
import pytest

from core.BackTestEngine import BackTestEngine
from services.research_loop.bars_adapter import build_engine_bars


CSV_TEXT = (
    "date,open,high,low,close,volume,symbol\n"
    "2024-01-01,100,102,99,101,1000000,AMD\n"
    "2024-01-02,101,103,100,102,1100000,AMD\n"
    "2024-01-03,102,104,101,103,1200000,AMD\n"
    "2024-01-04,103,105,102,104,1300000,AMD\n"
)


@pytest.fixture
def repo_with_csv(tmp_path):
    """A minimal repo tree containing one real bars CSV for AMD.

    It sits at the canonical Live/data/market_bars/<SYMBOL>_<TF>.csv path. Until
    bd ReEquity-7ti.9 it was Live/data/catalog/AMD_1d_bars.csv, found only
    because a repo-wide rglob ranked any path mentioning "amd"; that bead makes
    a CSV outside market_bars invisible by design, so the fixture moved with it.
    """
    market_bars = tmp_path / "Live" / "data" / "market_bars"
    market_bars.mkdir(parents=True)
    (market_bars / "AMD_1d.csv").write_text(CSV_TEXT, encoding="utf-8")
    return tmp_path


@pytest.fixture
def repo_without_csv(tmp_path):
    """A repo tree with the data directories present but no bars at all."""
    (tmp_path / "Live" / "data" / "catalog").mkdir(parents=True)
    return tmp_path


def test_engine_input_is_a_dataframe(repo_with_csv):
    """The payload the engine is handed must be a DataFrame, not a dict."""
    payload = build_engine_bars(repo_root=repo_with_csv, symbol="AMD", timeframe="1d")

    assert payload is not None
    assert isinstance(payload.engine_input, pd.DataFrame), (
        f"engine_input is {type(payload.engine_input).__name__}; BackTestEngine.run "
        "calls bars.empty and _clean_bars, so a dict can never be consumed"
    )


def test_engine_input_survives_the_engines_own_bar_cleaning(repo_with_csv):
    """_clean_bars is the real contract: it RAISES on a missing column.

    Asserting on the engine's own cleaner rather than on a column list means
    this test keeps protecting us if the engine's requirements change.
    """
    payload = build_engine_bars(repo_root=repo_with_csv, symbol="AMD", timeframe="1d")
    assert payload is not None

    cleaned = BackTestEngine()._clean_bars(payload.engine_input)

    assert not cleaned.empty
    assert len(cleaned) == 4


def test_real_csv_is_reported_as_loaded_not_synthetic(repo_with_csv):
    payload = build_engine_bars(repo_root=repo_with_csv, symbol="AMD", timeframe="1d")

    assert payload is not None
    assert payload.note == "loaded_from_csv"
    assert payload.row_count == 4
    assert payload.source_path.endswith("AMD_1d.csv")


def test_refuses_to_fabricate_when_synthetic_is_not_allowed(repo_without_csv):
    """The D4 fix: no data must mean no bars, not invented bars.

    A caller doing real research opts out of the synthetic generator, and must
    get nothing back rather than a plausible-looking random walk.
    """
    payload = build_engine_bars(
        repo_root=repo_without_csv, symbol="AMD", timeframe="1d", allow_synthetic=False
    )

    assert payload is None, (
        f"expected None for a symbol with no data; got note={getattr(payload, 'note', None)!r} "
        f"with {getattr(payload, 'row_count', None)} fabricated rows"
    )


def test_synthetic_is_still_available_when_explicitly_requested(repo_without_csv):
    """Fixtures and demos may still want generated bars — but must ask for it."""
    payload = build_engine_bars(
        repo_root=repo_without_csv, symbol="AMD", timeframe="1d", allow_synthetic=True
    )

    assert payload is not None
    assert payload.note == "synthetic_fallback"
    assert payload.source_path == "synthetic"
    assert isinstance(payload.engine_input, pd.DataFrame)
    assert not payload.engine_input.empty


def test_synthetic_is_not_the_default(repo_without_csv):
    """Opt-in, not opt-out.

    This is the assertion that actually closes D4. If the default ever flips
    back, every "real" Research Loop evaluation silently becomes a backtest of
    invented prices again, reported at the highest confidence rating.
    """
    payload = build_engine_bars(repo_root=repo_without_csv, symbol="AMD", timeframe="1d")

    assert payload is None, (
        "build_engine_bars fabricated synthetic bars by DEFAULT. A caller that "
        "forgets the flag must get no data, never invented data (bd ReEquity-7ti.6)."
    )
