"""Fake the shared HTTP client's session, so tests see what would be sent."""
from __future__ import annotations

from typing import Any, Callable

from requests.structures import CaseInsensitiveDict

from services.net import http_client


class FakeResponse:
    def __init__(self, content: str | bytes = b"", status: int = 200, headers=None):
        self.content = content.encode("utf-8") if isinstance(content, str) else content
        self.status_code = status
        self.headers = CaseInsensitiveDict(headers or {})
        self.url = ""

    def close(self) -> None:
        pass


def install_fake_session(monkeypatch, respond: Callable[[str], FakeResponse]) -> list[dict[str, Any]]:
    """Swap in a real HttpClient over a fake session; returns the recorded calls."""
    calls: list[dict[str, Any]] = []

    class _Session:
        def request(self, method, url, **kwargs):
            response = respond(url)  # a refused (raising) request is not recorded
            calls.append({"method": method, "url": url, **kwargs})
            return response

    client = http_client.HttpClient(session=_Session(), sleep=lambda seconds: None)
    monkeypatch.setattr(http_client, "default_client", client)
    return calls
