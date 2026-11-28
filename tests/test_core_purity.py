"""Regression guard: the engines in Live/core/ must not persist anything.

bd ReEquity-0ih.9. `StrategyEngine.py` and `BackTestEngine.py` used to carry
appended "v24.6 direct producer wiring" blocks that monkey-patched the module at
import time, so every `run()` call wrote a JSON artifact and inserted
experiment_runs + strategy_runs rows. One unguarded 25-test run produced 102 of
each. Capture now belongs to the orchestration layer, which knows whether a run
is research or a smoke test.

This test runs in a SUBPROCESS with the disable guards explicitly REMOVED from
the environment. That matters: tests/conftest.py sets those guards for the rest
of the suite, so an in-process assertion here would pass trivially and prove
nothing. The only honest check is to run the engines the way a naive script
would and confirm nothing is written.
"""
from __future__ import annotations

import os
import subprocess
import sys
import textwrap

import pytest

pytestmark = pytest.mark.smoke

PROBE = textwrap.dedent(
    """
    import json, sys
    from pathlib import Path
    sys.path.insert(0, "Live")

    import pandas as pd
    from core.StrategyEngine import StrategyEngine
    from core.BackTestEngine import BackTestEngine

    managed = Path("Live/data/managed_artifacts")
    before = {str(p) for p in managed.rglob("*") if p.is_file()} if managed.exists() else set()

    bars = pd.read_csv("tests/fixtures/bars_deterministic.csv")
    bars["time"] = pd.to_datetime(bars["time"])
    script = (
        "fast = ta.ema(close, 9)\\n"
        "slow = ta.ema(close, 21)\\n"
        "buy when ta.crossover(fast, slow)\\n"
        "sell when ta.crossunder(fast, slow)\\n"
    )
    result = StrategyEngine().run(script, bars)
    bt = BackTestEngine().run(bars, result.signals, initial_cash=100_000.0, quantity=10)

    after = {str(p) for p in managed.rglob("*") if p.is_file()} if managed.exists() else set()
    print(json.dumps({
        "signals": len(result.signals),
        "trades": len(bt.trades),
        "created": sorted(after - before),
    }))
    """
)


def test_engines_persist_nothing_without_guards(repo_root):
    """Run the engines with the disable guards REMOVED. Nothing may be written."""
    env = {k: v for k, v in os.environ.items()}
    # Remove the guards so this is a real test and not a tautology.
    env.pop("ALGOTRADER_ENABLE_QUANT_WIRING", None)
    env.pop("ALGOTRADER_ENABLE_DIRECT_PRODUCER_WIRING", None)
    env["PYTHONDONTWRITEBYTECODE"] = "1"

    proc = subprocess.run(
        [sys.executable, "-c", PROBE],
        cwd=repo_root,
        env=env,
        capture_output=True,
        text=True,
        timeout=180,
    )
    assert proc.returncode == 0, f"probe failed:\n{proc.stderr[-2000:]}"

    payload = None
    for line in proc.stdout.splitlines():
        line = line.strip()
        if line.startswith("{"):
            payload = __import__("json").loads(line)
    assert payload is not None, f"probe produced no result line:\n{proc.stdout[-2000:]}"

    # The engines must still actually work — a silent no-op would also write
    # nothing and would pass a weaker version of this test.
    assert payload["signals"] > 0, "engine produced no signals; fixture or engine broke"
    assert payload["trades"] > 0, "backtest produced no trades; the probe proves nothing"

    assert not payload["created"], (
        "Live/core/ engines wrote artifacts with the disable guards removed: "
        f"{payload['created'][:5]}\n"
        "An import-time producer-wiring block has been reintroduced into "
        "core/. Capture belongs in the orchestration layer "
        "(services.quant_schema.result_capture.capture_*). See bd ReEquity-0ih.9."
    )


def test_no_producer_wiring_blocks_in_core(repo_root):
    """Static guard: the appended wiring blocks must not come back.

    Cheaper and more specific than the behavioural test above, and it catches a
    reintroduction even if the writing path changes.
    """
    offenders = []
    for name in ("StrategyEngine.py", "BackTestEngine.py", "IndicatorEngine.py",
                 "PaperBroker.py", "RiskGuard.py", "ReplayModule.py"):
        path = repo_root / "Live" / "core" / name
        if not path.exists():
            continue
        text = path.read_text()
        if "wire_current_module" in text or "producer_runtime" in text.replace(
            "# The \"v24.6 direct producer wiring\"", ""
        ):
            # Allow the explanatory comment, not a live call.
            for lineno, line in enumerate(text.splitlines(), 1):
                stripped = line.strip()
                if stripped.startswith("#"):
                    continue
                if "wire_current_module" in stripped or "producer_runtime" in stripped:
                    offenders.append(f"{name}:{lineno}: {stripped}")

    assert not offenders, (
        "producer wiring reintroduced into Live/core/:\n  " + "\n  ".join(offenders)
    )
