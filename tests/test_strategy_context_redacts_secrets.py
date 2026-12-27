"""Strategy context sent to the AI or exported to disk has its secrets redacted.

bd ReEquity-azz. ``strategy_context_callbacks`` imported ``redact_secrets`` from
a module that never defined it, inside ``try/except`` with an identity
fallback, so every export and AI-context attach shipped API keys verbatim.

These tests drive the real export callback bodies (captured from
``register_strategy_ai_context_callbacks``) and the attach path's merge step.
"""

from __future__ import annotations

import json

import pytest

from services.ai import strategy_context_callbacks as module

API_KEY = "sk-live-9f8e7d6c5b4a3210"
SCRIPT = f'API_KEY = "{API_KEY}"\nclass MyStrategy:\n    pass\n'
RESULTS = f"Sharpe 1.2\nAuthorization: Bearer {API_KEY}"


class _CapturingApp:
    """Stands in for ``dash.Dash``: records each callback's undecorated function."""

    def __init__(self) -> None:
        self.callbacks: dict[str, object] = {}

    def callback(self, *args, **kwargs):
        def decorator(fn):
            self.callbacks[fn.__name__] = fn
            return fn

        return decorator


@pytest.fixture
def callbacks() -> dict[str, object]:
    app = _CapturingApp()
    module.register_strategy_ai_context_callbacks(app)
    return app.callbacks


def _states(script: str = SCRIPT, results: str = RESULTS) -> list:
    # strategy_script, symbol, timeframe, replay_start, replay_end,
    # initial_cash, quantity, backtest_results, dashboard_chart_state, watch_chart_state
    return [script, "AMD", "1d", "2026-01-01", "2026-06-30", 10000, 10, results, None, None]


def test_markdown_export_redacts_api_keys(callbacks):
    download = callbacks["export_strategy_context_markdown"](1, *_states())
    text = download["content"]
    assert API_KEY not in text
    assert "[REDACTED]" in text
    # Redaction removes the secret, not the strategy around it.
    assert "class MyStrategy" in text
    assert "Sharpe 1.2" in text


def test_json_export_redacts_api_keys(callbacks):
    download = callbacks["export_strategy_context_json"](1, *_states())
    payload = json.loads(download["content"])
    assert API_KEY not in download["content"]
    assert "[REDACTED]" in payload["strategy_script"]
    assert "[REDACTED]" in payload["backtest_results_text"]


def test_attached_ai_context_redacts_secrets_already_in_the_box():
    merged = module._merge_context_text(f"notes\npassword: {API_KEY}", "new context")
    assert API_KEY not in merged
    assert "new context" in merged
