"""Shared fixtures for the ReEquity test suite.

Live/ is placed on sys.path by the ``pythonpath`` setting in pyproject.toml,
mirroring how Live/app.py imports (``from callbacks import ...``).

WHY THE ENV GUARDS BELOW STILL EXIST — read before removing them.

The guards are a BELT-AND-BRACES measure, not a live necessity. The mechanism
they were written against is gone: ``Live/core/StrategyEngine.py`` and
``Live/core/BackTestEngine.py`` used to carry an appended
"# BEGIN v24.6 direct producer wiring" block that called
``producer_runtime.wire_current_module()`` at import time, monkey-patching the
module so that EVERY ``run()`` call wrote a JSON artifact and inserted
``experiment_runs`` + ``strategy_runs`` rows. One unguarded 25-test run
produced 102 artifacts and 102 rows in each of two tables.

Those blocks were deleted from the engines in commit ``182052b`` ("Retored and
remove code that was not being used by the Autolab"), and the three wiring
modules behind them — ``producer_runtime.py``, ``direct_producer_wiring.py``
and ``runtime_wiring.py`` — were deleted in commit ``d940de6`` (2026-11-28).
Capture is now explicit and lives in the orchestration layer:
``services.quant_schema.capture_api.capture_research_run(reason=..., source=...)``.
``tests/test_core_purity.py:65-66`` asserts the engines write nothing with
these guards REMOVED, and ``tests/test_capture_api.py:163`` asserts no
module-level ``wire_current_module`` call exists anywhere.

So why keep them? Because ``ALGOTRADER_ARTIFACT_DB_INGEST`` is genuinely live
(``artifact_writer.py:169`` reads it as an opt-OUT kill switch), and because
``capture_api.capture_enabled()`` reads both ``ALGOTRADER_ENABLE_*`` variables
— a test that triggers a real capture path would otherwise write to the user's
catalog. They are set at module scope rather than in a fixture because they
must be in place before any Live import. Do not move them into a fixture.
"""
from __future__ import annotations

import os
import tempfile

# MUST run before any `Live/` import. pytest imports conftest first, so this is
# the only reliable place for it.
# SAFETY_ENV is also what the browser tests (tests/browser/conftest.py) force
# into the environment of the Live/app.py subprocess they boot.
SAFETY_ENV = {
    "ALGOTRADER_ENABLE_QUANT_WIRING": "0",
    "ALGOTRADER_ENABLE_DIRECT_PRODUCER_WIRING": "0",
    # Artifact DB ingestion is ON by default as of bd ReEquity-5ut.12 (ReEquity
    # is a local-first tool, so the catalog should fill up on a stock install).
    # The test suite must NOT inherit that: any test calling save_json() without
    # ingest=False would otherwise write rows into the real catalog at
    # Live/data/catalog/data_catalog.sqlite. That is precisely how one unguarded
    # 25-test run previously produced 102 artifacts and 102 rows in each of two
    # tables. Tests that exercise ingestion deliberately set this to "1"
    # themselves via monkeypatch, against a tmp_path repo root.
    "ALGOTRADER_ARTIFACT_DB_INGEST": "0",
    # Keep IBKR autostart off: Live/app.py only skips rt.start() for non-ibkr.
    "MARKET_DATA_PROVIDER": "csv",
    # The first-run setup dialog (bd ReEquity-bhp) covers the page until setup
    # is saved or skipped. Booted apps start "skipped" so it does not sit over
    # the screens other tests drive; tests of the dialog set this themselves.
    "REEQUITY_SETUP_STATUS": "skipped",
    # Never load the owner's real .env. Without this, any test that boots the
    # app (load_app_env) copies the real keys into os.environ for the rest of
    # the run -- a saved SEC contact then turns every later "sends the default
    # User-Agent" assertion red, and only in a checkout that has a .env, which
    # agent worktrees never do. REEQUITY_ENV_FILE names the ONE file to load;
    # this one does not exist, so nothing is loaded. Tests of the setup form
    # point it at their own tmp_path file.
    "REEQUITY_ENV_FILE": os.path.join(
        tempfile.gettempdir(), f"reequity-test-suite-{os.getpid()}", "absent.env"
    ),
}
for _name, _value in SAFETY_ENV.items():
    os.environ.setdefault(_name, _value)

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
def app_module():
    """Import ``Live/app.py`` once per session, with IBKR autostart disabled.

    Shared here rather than per test module because the import has real side
    effects: it builds the Dash app, registers every subsystem, and constructs
    ``RealTimeIB``. Two module-scoped copies would still hit the ``sys.modules``
    cache, but they would also hide which test first paid for the import — and
    ``STARTUP_HEALTH`` is populated exactly once, so any test asserting on it
    needs the same instance everyone else saw.
    """
    try:
        import app as app_module  # noqa: PLC0415  (Live/ is on sys.path via pyproject)
    except Exception as exc:  # pragma: no cover - this IS the failure we report
        pytest.fail(f"Live/app.py failed to import: {type(exc).__name__}: {exc}")
    return app_module


#: The contact the suite runs as. SEC requires a contact email in the
#: User-Agent (bd ReEquity-6ib) and the app now refuses to send an SEC request
#: without one, so a test whose fake answers sec.gov needs one configured.
#: Kept in the bot form the setup panel writes, so the generic identity the
#: other sources see still looks like a real install.
TEST_SEC_CONTACT = "tests@example.invalid"
TEST_RESEARCH_IDENTITY = f"ReEquity/1.0 ({TEST_SEC_CONTACT})"


@pytest.fixture
def sec_contact_configured(monkeypatch) -> str:
    """Run as an install whose SEC contact has been set; returns the address.

    Requested (usually by a module-level autouse fixture) in the test files
    whose fakes answer sec.gov. It is deliberately NOT global: the tests that
    assert BLS, FRED, Treasury and World Bank still get the URL-only
    DEFAULT_USER_AGENT must run with nothing configured, because that is the
    behaviour they protect.
    """
    monkeypatch.setenv("REEQUITY_USER_AGENT", TEST_RESEARCH_IDENTITY)
    monkeypatch.delenv("SEC_USER_AGENT", raising=False)
    return TEST_SEC_CONTACT


@pytest.fixture(scope="session")
def safety_env() -> dict[str, str]:
    """The env guards above, for tests that spawn the app in a subprocess."""
    return dict(SAFETY_ENV)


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
