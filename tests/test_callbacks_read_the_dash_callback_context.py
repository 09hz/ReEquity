"""Every registered callback that reads ``ctx`` gets dash's callback context.

bd ReEquity-37j.4 moves callbacks out of Live/callbacks.py into per-surface
modules that receive a CallbackContext. Those modules also import dash's
``ctx`` and their callbacks read ``ctx.triggered_id``. If the context object
were bound to a parameter or local named ``ctx``, it would shadow dash's
``ctx`` in every closure. The callbacks would still register, the app would
still boot and the wiring golden would still match. The callback would raise
AttributeError only when a user clicked something. This test closes that gap
by resolving the name ``ctx`` the way each callback function will at call time.
"""

from __future__ import annotations

import dash


def _unwrap(fn):
    while hasattr(fn, "__wrapped__"):
        fn = fn.__wrapped__
    return fn


def _resolved_ctx(fn):
    """What the name ``ctx`` refers to inside ``fn``, or a sentinel if unused."""
    code = fn.__code__
    if "ctx" in code.co_freevars:
        return fn.__closure__[code.co_freevars.index("ctx")].cell_contents
    if "ctx" in code.co_names:
        return fn.__globals__.get("ctx")
    return _UNUSED


_UNUSED = object()


def test_callbacks_that_read_ctx_resolve_it_to_the_dash_callback_context(app_module):
    readers = []
    wrong = []
    for entry in app_module.app.callback_map.values():
        callback = entry.get("callback")
        if callback is None:
            continue
        fn = _unwrap(callback)
        resolved = _resolved_ctx(fn)
        if resolved is _UNUSED:
            continue
        readers.append(fn.__name__)
        if resolved is not dash.ctx:
            wrong.append(f"{fn.__module__}.{fn.__name__}: ctx is {type(resolved).__name__}")

    assert not wrong, "callbacks whose `ctx` is not dash.ctx:\n" + "\n".join(wrong)
    # The surfaces this lane moves must actually be covered, or the check is vacuous.
    for name in (
        "handle_manual_paper_trade",
        "render_paper_trading_panels",
        "render_strategy_help_content",
        "update_strategy_script_store",
        "control_replay",
    ):
        assert name in readers, f"{name} no longer reads ctx; update this test deliberately"
