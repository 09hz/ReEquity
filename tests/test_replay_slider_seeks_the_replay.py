"""Dragging the Watch replay slider seeks the replay; the buttons do not.

bd ReEquity-gwi. control_replay (Play / Pause / Step / Rewind) carried a
slider-seek block pasted after the Rewind branch's ``return``. It never ran and
read an undefined ``current_idx``. It looked like the slider had no handler.
It has one: seek_replay_from_slider is the only callback with
``replay-slider.value`` as an Input that moves the replay (save_watch_state
also listens, but only persists the value). The dead block was deleted. These
tests pin the slider path that exists, so deleting it would be noticed:

- a user drag to a new index pauses playback and seeks there;
- the programmatic echo (sync_watch_replay_slider writing the current index
  back into the slider) is ignored, so it cannot fight the replay clock;
- Rewind only rewinds; it never seeks to an index.

No IBKR: register_callbacks runs against a bare Dash app with in-memory fakes.
"""

from __future__ import annotations

from contextvars import copy_context

import pytest
from dash import Dash, no_update
from dash._callback_context import context_value
from dash._utils import AttributeDict

from callbacks import register_callbacks


class _FakeReplay:
    def __init__(self, current_index: int = 10, max_index: int = 100) -> None:
        self.current_index = current_index
        self.max_index = max_index
        self.playing = True
        self.calls: list[tuple] = []

    def info(self) -> dict:
        return {
            "current_index": self.current_index,
            "max_index": self.max_index,
            "playing": self.playing,
        }

    def pause(self) -> None:
        self.calls.append(("pause",))
        self.playing = False

    def play(self) -> None:
        self.calls.append(("play",))
        self.playing = True

    def set_index(self, index: int) -> None:
        self.calls.append(("set_index", index))
        self.current_index = index

    def rewind(self, steps: int = 1) -> None:
        self.calls.append(("rewind", steps))
        self.current_index = max(1, self.current_index - steps)

    def forward(self, steps: int = 1) -> None:
        self.calls.append(("forward", steps))
        self.current_index = min(self.max_index, self.current_index + steps)


@pytest.fixture
def replay():
    return _FakeReplay()


@pytest.fixture
def app(replay):
    app = Dash(__name__, suppress_callback_exceptions=True)
    register_callbacks(app, rt=object(), replay_service=replay, symbol_options=[], timeframe_map={})
    return app


def _server_callbacks(app):
    """(undecorated function) for every server callback; clientside ones have none."""
    return [
        entry["callback"].__wrapped__
        for entry in app.callback_map.values()
        if entry.get("callback") is not None
    ]


def _callback(app, name: str):
    matches = [fn for fn in _server_callbacks(app) if fn.__name__ == name]
    assert len(matches) == 1, f"{name}: {len(matches)} callbacks registered"
    return matches[0]


def _call(fn, prop_id: str, *args):
    def run():
        context_value.set(AttributeDict(triggered_inputs=[{"prop_id": prop_id, "value": args[0]}]))
        return fn(*args)

    return copy_context().run(run)


def _slider_input_owners(app) -> set[str]:
    owners = set()
    for entry in app.callback_map.values():
        if entry.get("callback") is None:
            continue
        for dep in entry["inputs"]:
            if dep["id"] == "replay-slider" and dep["property"] == "value":
                owners.add(entry["callback"].__wrapped__.__name__)
    return owners


def test_only_the_seek_callback_moves_the_replay_on_a_slider_change(app):
    assert _slider_input_owners(app) == {"seek_replay_from_slider", "save_watch_state"}


def test_dragging_the_slider_pauses_and_seeks(app, replay):
    seek = _callback(app, "seek_replay_from_slider")

    status, trigger = _call(seek, "replay-slider.value", 42, 3, "watch")

    assert replay.calls == [("pause",), ("set_index", 42)]
    assert status == "Replay moved to 42 / 100"
    assert trigger == 4


def test_a_drag_past_the_end_is_clamped_to_the_last_bar(app, replay):
    seek = _callback(app, "seek_replay_from_slider")

    _call(seek, "replay-slider.value", 500, 0, "watch")

    assert replay.calls[-1] == ("set_index", 100)


def test_the_slider_echoing_the_current_index_does_not_seek(app, replay):
    seek = _callback(app, "seek_replay_from_slider")

    result = _call(seek, "replay-slider.value", replay.current_index, 3, "watch")

    assert result == (no_update, no_update)
    assert replay.calls == []
    assert replay.playing is True


def test_rewind_rewinds_one_bar_and_never_seeks(app, replay):
    control = _callback(app, "control_replay")

    status, trigger = _call(control, "replay-rewind.n_clicks", None, None, None, 1, 7, "watch")

    assert replay.calls == [("rewind", 1)]
    assert status == "Replay rewound to 9"
    assert trigger == 8
