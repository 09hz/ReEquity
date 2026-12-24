"""The Newsroom offers exactly one primary action: Fetch Research.

It is what populates the surface; every other action operates on what it
returned. Bulk approval in particular must not be the loudest button on screen.
"""
from __future__ import annotations

import socket
from collections.abc import Iterator
from typing import Any

import pytest

from ui.newsroom_ui import build_newsroom_tab

# The classes style.workstation.css fills with --action-bg.
PRIMARY_CLASSES = {
    "primary",
    "primary-button",
    "autolab-button-primary",
    "data-library-button-primary",
    "strategy-run-btn",
    "research-loop-run-button",
    "active",
}


def _walk(node: Any) -> Iterator[Any]:
    if isinstance(node, (list, tuple)):
        for item in node:
            yield from _walk(item)
    elif hasattr(node, "to_plotly_json"):
        yield node
        yield from _walk(getattr(node, "children", None))


def test_fetch_research_is_the_only_primary_action(monkeypatch: pytest.MonkeyPatch) -> None:
    def no_network(*args: Any, **kwargs: Any) -> None:
        raise AssertionError("building the Newsroom layout must not touch the network")

    monkeypatch.setattr(socket.socket, "connect", no_network)

    primary = [
        getattr(node, "id", None)
        for node in _walk(build_newsroom_tab())
        if PRIMARY_CLASSES & set((getattr(node, "className", None) or "").split())
    ]

    assert primary == ["newsroom-fetch"]
