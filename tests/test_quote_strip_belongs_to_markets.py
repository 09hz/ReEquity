"""The top-bar quote strip shows a quote only on the Markets screen.

Only the Markets (``dashboard``) renderer fills ``quote-strip``. Before
bd ReEquity-5yb, leaving Markets returned ``no_update`` for it, so the strip
kept the last "LIVE · ..." quote, frozen, on every other screen, while on a
fresh load (which opens on Research) it was empty. The decision: the strip
belongs to Markets. It is cleared on leaving Markets and stays empty elsewhere,
rather than gaining a second quote path that would subscribe market data on
screens that never show a chart.
"""
from __future__ import annotations

from contextvars import copy_context

import pytest
from dash import no_update
from dash._callback_context import context_value
from dash._utils import AttributeDict

pytestmark = pytest.mark.smoke


@pytest.fixture(scope="module")
def render_markets(app_module):
    """The undecorated Markets renderer, called with a chosen trigger."""
    entries = [
        entry
        for entry in app_module.app.callback_map.values()
        if any(
            out.component_id == "quote-strip"
            for out in (
                entry["output"] if isinstance(entry["output"], list) else [entry["output"]]
            )
        )
    ]
    assert len(entries) == 1, "exactly one callback should own quote-strip"
    fn = entries[0]["callback"].__wrapped__

    def call(trigger: str | None, screen: str):
        triggered = [{"prop_id": f"{trigger}.value" if trigger else ".", "value": screen}]

        def run():
            context_value.set(AttributeDict(triggered_inputs=triggered))
            return fn(0, "AAPL", "1m", {}, screen)

        return copy_context().run(run)

    return call


@pytest.mark.parametrize("screen", ["newsroom", "trends", "watch", "settings"])
def test_leaving_markets_clears_the_quote_strip(render_markets, screen):
    strip, *_ = render_markets("main-tabs", screen)
    assert strip == "", f"a quote left in the top bar on {screen!r}: {strip!r}"


def test_off_markets_ticks_do_not_touch_the_quote_strip(render_markets):
    """The 500 ms interval keeps firing elsewhere; it must not send updates."""
    assert render_markets("ui-interval", "newsroom") == (
        no_update,
        no_update,
        no_update,
        no_update,
    )
