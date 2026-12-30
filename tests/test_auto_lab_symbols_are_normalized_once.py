"""Auto Lab records real tickers, never punctuation it split out of the input.

bd ReEquity-2e8. Theme runs in the owner's catalog recorded the symbol ``]``:
``config_json`` symbols ``["]"]``, 15 ``strategy_runs`` rows with
``symbol=']'`` and 3 ``universe_runs`` rows with ``symbols_json ["]"]``. The
Theme run's own symbol parser split on commas and kept whatever was left, so a
bracketed or quoted value (a pasted JSON list, or the trailing ``]`` a
controlled React input keeps when the rest of a paste is dropped) became a
"symbol", was looked up as a symbol, failed as a symbol, and was stored as one.

The fix is one normaliser for every Auto Lab path
(``services.ai.auto_lab_orchestrator.symbols.normalize_symbols``): upper-case
tickers only, punctuation-only tokens rejected, and a run whose symbols do not
resolve fails with a reason instead of recording a bogus or empty symbol.
"""

from __future__ import annotations

from typing import Any

import pytest
from theme_run_support import temp_live_root, theme_config

from services.ai.auto_lab_orchestrator.symbols import normalize_symbols
from services.ai.auto_lab_orchestrator.theme_models import ThemeRunConfig
from services.ai.auto_lab_orchestrator.theme_runner import run_theme

# The input shapes the Symbols box and its callers really produce.
REAL_INPUT_SHAPES: list[tuple[Any, list[str]]] = [
    (["AMD", "NVDA"], ["AMD", "NVDA"]),
    ('["AMD","NVDA"]', ["AMD", "NVDA"]),
    ('["AMD", "NVDA"]', ["AMD", "NVDA"]),
    ("AMD,NVDA", ["AMD", "NVDA"]),
    ("amd, nvda", ["AMD", "NVDA"]),
    ("AMD NVDA", ["AMD", "NVDA"]),
    ("AMD;NVDA", ["AMD", "NVDA"]),
    ("BRK.B,RDS-A", ["BRK.B", "RDS-A"]),
    ("AMD,AMD,amd", ["AMD"]),
    ("", []),
    (None, []),
    ("]", []),
    ("[]", []),
    (",]", []),
    (['"AMD"', "]"], ["AMD"]),
]


@pytest.mark.parametrize("value,expected", REAL_INPUT_SHAPES)
def test_normalizer_keeps_tickers_and_drops_punctuation(value, expected) -> None:
    assert normalize_symbols(value) == expected


@pytest.mark.parametrize("value,expected", REAL_INPUT_SHAPES)
def test_theme_config_records_only_real_tickers(value, expected) -> None:
    """``config_json`` is written from this, which is how ``["]"]`` was stored."""
    config = ThemeRunConfig(symbols=value)
    assert config.normalized_symbols() == expected
    assert config.to_dict()["symbols"] == expected


def test_theme_run_from_the_browser_never_passes_punctuation_on(monkeypatch) -> None:
    """The Run Theme callback, driven with a bracketed value from the Symbols box."""
    from ui import auto_lab_ui

    captured: dict[str, Any] = {}

    class _FakeApp:
        def __init__(self) -> None:
            self.callbacks: dict[str, Any] = {}

        def callback(self, *args, **_kwargs):
            def decorate(func):
                self.callbacks[args[0].component_id] = func
                return func

            return decorate

    def _fake_run_theme(config):
        captured["symbols"] = config.normalized_symbols()
        raise AssertionError("the run should not start for this test")

    monkeypatch.setattr("services.ai.auto_lab_orchestrator.theme_runner.run_theme", _fake_run_theme)
    app = _FakeApp()
    auto_lab_ui.register_theme_run_callbacks(app)
    run_from_browser = app.callbacks["main-autolab-theme-status"]

    status, _report = run_from_browser(1, "mining", '["BHP","FCX"]', 5, {})
    assert captured["symbols"] == ["BHP", "FCX"]
    assert "]" not in str(status) or "BHP" in str(status)


def test_theme_run_from_the_browser_refuses_a_punctuation_only_value(monkeypatch) -> None:
    """``]`` alone resolves to nothing, so no run starts and nothing is recorded."""
    from ui import auto_lab_ui

    class _FakeApp:
        def __init__(self) -> None:
            self.callbacks: dict[str, Any] = {}

        def callback(self, *args, **_kwargs):
            def decorate(func):
                self.callbacks[args[0].component_id] = func
                return func

            return decorate

    def _must_not_run(config):  # pragma: no cover - the point of the test
        raise AssertionError(f"a Theme run started with symbols {config.symbols!r}")

    monkeypatch.setattr("services.ai.auto_lab_orchestrator.theme_runner.run_theme", _must_not_run)
    app = _FakeApp()
    auto_lab_ui.register_theme_run_callbacks(app)
    status, _report = app.callbacks["main-autolab-theme-status"](1, "mining", "]", 5, {})
    assert "symbol" in str(status).lower()


def test_theme_run_with_no_resolvable_symbols_fails_with_a_reason(tmp_path) -> None:
    """A headless caller gets an error, not a run that records ``]`` or nothing."""
    live = temp_live_root(tmp_path)
    with pytest.raises(ValueError) as excinfo:
        run_theme(theme_config(live, ["]"]))
    message = str(excinfo.value)
    assert "symbol" in message.lower()
    # Nothing was written: no report directory, no catalog.
    assert not (live / "data" / "auto_lab_theme_runs").exists()


def test_every_auto_lab_symbol_path_uses_the_one_normalizer() -> None:
    """Rule 6: one implementation. Each sibling path agrees, shape for shape."""
    from services.ai.auto_lab_orchestrator import (
        auto_lab_main_callbacks,
        auto_lab_ui_launcher,
        symbol_discovery,
        universe_runner,
        walk_forward_runner,
    )

    # Re-exports, not copies: the same function object.
    assert symbol_discovery.normalize_symbols is normalize_symbols

    list_paths: list[Any] = [
        symbol_discovery.normalize_symbols,
        universe_runner._parse_symbols,
        walk_forward_runner._parse_symbols,
    ]
    csv_paths: list[Any] = [auto_lab_ui_launcher._safe_symbols]
    for value, expected in REAL_INPUT_SHAPES:
        for parse in list_paths:
            assert parse(value) == expected, f"{parse.__module__} on {value!r}"
        for to_csv in csv_paths:
            assert to_csv(value) == ",".join(expected), f"{to_csv.__module__} on {value!r}"
    # The main callbacks' CSV builder keeps its documented default fallback.
    assert auto_lab_main_callbacks._clean_symbols('["AMD","NVDA"]') == "AMD,NVDA"
    assert auto_lab_main_callbacks._clean_symbols("]") == "AMD,NVDA,MSFT,AAPL,TSLA"
