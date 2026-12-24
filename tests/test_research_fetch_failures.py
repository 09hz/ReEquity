"""OpenAlex and the series fetchers report distinct failures (bd ReEquity-liz.7)."""
from __future__ import annotations

import pytest
import requests
from fake_http import FakeResponse, install_fake_session

from services.net import http_client
from services.research import openalex_adapter
from services.research.query_planner import plan_query
from services.research.series import fetch_fred_observation_rows, transport


def _openalex():
    openalex_adapter._CACHE.clear()
    openalex_adapter.fetch_openalex_works(plan_query("inflation", selected_sources=["openalex"]))


def _series():
    transport.read_url("https://example.invalid/series", accept="application/json")


def _fred():
    fetch_fred_observation_rows("UNRATE", cache_ttl_seconds=0)


def _unreachable(url):
    raise requests.ConnectionError("down")


@pytest.mark.parametrize("fetch", [_openalex, _series, _fred])
@pytest.mark.parametrize(
    "respond,expected",
    [
        (_unreachable, http_client.NetworkError),
        (lambda url: FakeResponse(status=404), http_client.StatusError),
        (lambda url: FakeResponse(status=503), http_client.RetriesExhausted),
    ],
    ids=["unreachable", "404", "gave-up"],
)
def test_the_failure_type_reaches_the_caller(monkeypatch, fetch, respond, expected):
    install_fake_session(monkeypatch, respond)
    with pytest.raises(expected):
        fetch()
