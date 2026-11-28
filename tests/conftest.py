"""Shared fixtures for the ReEquity test suite.

Live/ is placed on sys.path by the ``pythonpath`` setting in pyproject.toml,
mirroring how Live/app.py imports (``from callbacks import ...``).

CRITICAL — read before adding a test that touches Live/core/ or Live/app.py.

The core engines are NOT side-effect free. `Live/core/StrategyEngine.py:1496`
and `Live/core/BackTestEngine.py:449` each carry an appended
"# BEGIN v24.6 direct producer wiring" block that calls
`services.quant_schema.producer_runtime.wire_current_module(__name__, globals())`
at import time. That monkey-patches the module so that EVERY call to
`StrategyEngine.run()` / `BackTestEngine.run()`:

  * writes a JSON artifact under Live/data/managed_artifacts/
  * inserts a row into Live/data/catalog/artifact_writer.sqlite
  * runs the quant-schema migration and inserts experiment_runs +
    strategy_runs rows into Live/data/catalog/data_catalog.sqlite

An unguarded run of this suite therefore pollutes real project data with fake
experiments — the same defect this project already tracks for the Data Library
self-tests (bd ReEquity-5ut.5). The env vars below are set BEFORE any Live
module is imported, which is why they live at module scope here rather than in
a fixture. Do not move them into a fixture.

Tracked as bd ReEquity-0ih.9.
"""
from __future__ import annotations

import os

# MUST run before any `Live/` import. pytest imports conftest first, so this is
# the only reliable place for it.
os.environ.setdefault("ALGOTRADER_ENABLE_QUANT_WIRING", "0")
os.environ.setdefault("ALGOTRADER_ENABLE_DIRECT_PRODUCER_WIRING", "0")
# Artifact DB ingestion is ON by default as of bd ReEquity-5ut.12 (ReEquity is a
# local-first tool, so the catalog should fill up on a stock install). The test
# suite must NOT inherit that: any test calling save_json() without
# ingest=False would otherwise write rows into the real catalog at
# Live/data/catalog/data_catalog.sqlite. That is precisely how one unguarded
# 25-test run previously produced 102 artifacts and 102 rows in each of two
# tables. Tests that exercise ingestion deliberately set this to "1" themselves
# via monkeypatch, against a tmp_path repo root.
os.environ.setdefault("ALGOTRADER_ARTIFACT_DB_INGEST", "0")
# Keep IBKR autostart off: Live/app.py only skips rt.start() for non-ibkr.
os.environ.setdefault("MARKET_DATA_PROVIDER", "csv")

from pathlib import Path  # noqa: E402  (deliberate: env must be set first)

import pandas as pd  # noqa: E402
import pytest  # noqa: E402

REPO_ROOT = Path(__file__).resolve().parent.parent
LIVE_ROOT = REPO_ROOT / "Live"
FIXTURE_BARS = Path(__file__).resolve().parent / "fixtures" / "bars_deterministic.csv"


@pytest.fixture(scope="session", autouse=True)
def assert_no_persistence_side_effects():
    """Fail the run if the suite wrote research artifacts into project data.

    A guard on the guard: if the env-var names ever change upstream, the
    pollution would silently resume. This catches that.
    """
    managed = LIVE_ROOT / "data" / "managed_artifacts"
    before = set(managed.rglob("*")) if managed.exists() else set()
    yield
    after = set(managed.rglob("*")) if managed.exists() else set()
    created = sorted(str(p.relative_to(LIVE_ROOT)) for p in (after - before) if p.is_file())
    assert not created, (
        "the test suite wrote artifacts into Live/data/managed_artifacts: "
        f"{created[:5]}{'...' if len(created) > 5 else ''}\n"
        "The v24.6 direct producer wiring is active. Check the env guards at "
        "the top of tests/conftest.py (bd ReEquity-0ih.9)."
    )


@pytest.fixture(scope="session")
def repo_root() -> Path:
    return REPO_ROOT


@pytest.fixture(scope="session")
def live_root() -> Path:
    return LIVE_ROOT


@pytest.fixture(scope="session")
def bars() -> pd.DataFrame:
    """A small, fixed, committed bar set.

    Committed as CSV rather than generated so the golden values in the
    characterization tests stay meaningful across pandas/numpy versions —
    a generated fixture would let the INPUT drift silently and make a golden
    mismatch ambiguous.

    Columns match what BackTestEngine._clean_bars requires (open/high/low/close
    mandatory, time optional) plus volume.
    """
    df = pd.read_csv(FIXTURE_BARS)
    df["time"] = pd.to_datetime(df["time"])
    return df


@pytest.fixture
def golden(request: pytest.FixtureRequest):
    """Compare a value against a committed golden file, or write it on first run.

    Set REEQUITY_UPDATE_GOLDEN=1 to regenerate. Review the diff before
    committing a regenerated golden — an unexplained change means the refactor
    altered behaviour.
    """
    import json
    import os

    golden_dir = Path(__file__).resolve().parent / "golden"
    golden_dir.mkdir(exist_ok=True)

    def _check(name: str, value) -> None:
        path = golden_dir / f"{name}.json"
        payload = json.dumps(value, indent=2, sort_keys=True, default=str)
        if os.environ.get("REEQUITY_UPDATE_GOLDEN") == "1" or not path.exists():
            path.write_text(payload + "\n")
            if os.environ.get("REEQUITY_UPDATE_GOLDEN") != "1":
                pytest.skip(f"golden {name} created; re-run to assert against it")
            return
        expected = path.read_text().strip()
        assert payload == expected, (
            f"behaviour changed vs golden '{name}'.\n"
            f"If the change is intended, inspect the diff then regenerate with "
            f"REEQUITY_UPDATE_GOLDEN=1 .venv/bin/python -m pytest"
        )

    return _check
