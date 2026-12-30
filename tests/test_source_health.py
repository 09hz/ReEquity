"""The research source check never reports what it did not establish (bd ReEquity-liz.6).

Every request is faked at the shared client's session.
"""
from __future__ import annotations

import json
import socket

import pytest
import requests
from dash import Dash
from dash.exceptions import PreventUpdate

from fake_http import FakeResponse, install_fake_session
from services.research import source_health as health
from services.research.source_health_callbacks import (
    register_source_health_callbacks,
    run_source_health,
)
from services.research.sources import catalog
from ui.source_health_ui import RESULTS_ID, RUN_BUTTON_ID, build_source_health_layout

CHECKED = [source for source in catalog.all_sources() if source.health_check]
KEYED = [source for source in CHECKED if source.health_check.key_env_var]
KEY = "0123456789abcdef0123456789abcdef"


def _good(url: str) -> FakeResponse:
    if "fredgraph.csv" in url:
        return FakeResponse("observation_date,FEDFUNDS\n2026-11-01,4.0\n")
    if "api.stlouisfed.org" in url:
        return FakeResponse(json.dumps({"categories": [{"id": 0}]}))
    if "data.sec.gov" in url:
        return FakeResponse(json.dumps({"units": {"USD": [{}]}}))
    if "api.bls.gov" in url:
        return FakeResponse(json.dumps({"status": "REQUEST_SUCCEEDED", "Results": {"series": [{}]}}))
    if "apps.bea.gov" in url:
        return FakeResponse(json.dumps({"BEAAPI": {"Results": {"Dataset": [{}]}}}))
    raise AssertionError(f"unexpected request {url}")


def _unreachable(url: str) -> FakeResponse:
    raise requests.ConnectionError("refused")


def _rejected(url: str) -> FakeResponse:
    """Each source's own way of refusing a key."""
    if "api.stlouisfed.org" in url:
        message = "The value for variable api_key is not registered."
        return FakeResponse(json.dumps({"error_code": 400, "error_message": message}), status=400)
    if "api.bls.gov" in url:
        message = f"The key:{KEY} provided by the User is invalid."
        return FakeResponse(json.dumps({"status": "REQUEST_NOT_PROCESSED", "message": [message]}))
    if "apps.bea.gov" in url:
        error = {"APIErrorDescription": "Invalid Request - Invalid API UserId."}
        return FakeResponse(json.dumps({"BEAAPI": {"Results": {"Error": error}}}))
    return _good(url)


@pytest.fixture(autouse=True)
def no_network(monkeypatch):
    """Fail any test here that opens a connection.

    Recorded and asserted afterwards: the code under test turns a connection
    error into UNREACHABLE, so raising alone could pass unnoticed.
    """
    attempts = []

    def refuse(*args, **kwargs):
        attempts.append(args)
        raise OSError("network is not allowed in this test")

    monkeypatch.setattr(socket.socket, "connect", refuse)
    monkeypatch.setattr(socket, "getaddrinfo", refuse)
    yield
    assert attempts == []


@pytest.fixture(autouse=True)
def keys(monkeypatch):
    for source in KEYED:
        monkeypatch.setenv(source.health_check.key_env_var, KEY)


def _check_all(monkeypatch, respond):
    install_fake_session(monkeypatch, respond)
    return [health.check_source_health(source) for source in CHECKED]


@pytest.fixture(autouse=True)
def _sec_contact_is_configured(sec_contact_configured):
    """These fakes answer sec.gov, and SEC requests need a contact email.

    bd ReEquity-6ib: without one the app refuses to send the request at all,
    so the module runs as a configured install. The unconfigured case has its
    own tests in tests/test_sec_requests_carry_a_contact.py.
    """


def test_four_sources_declare_a_check():
    assert len(CHECKED) == 4


def test_a_good_answer_with_a_good_key_is_healthy(monkeypatch):
    for result in _check_all(monkeypatch, _good):
        assert (result.verdict, result.ok) == (health.HEALTHY, True), result.to_lines()
        assert result.details["reachable"] == "yes"
        assert result.details["http_status"] == 200
        assert result.details["checked_at"]


@pytest.mark.parametrize("source", KEYED, ids=lambda s: s.key)
def test_no_key_is_its_own_answer(monkeypatch, source):
    monkeypatch.delenv(source.health_check.key_env_var)
    calls = install_fake_session(monkeypatch, _good)

    result = health.check_source_health(source)

    assert (result.verdict, result.ok) == (health.NO_KEY, False)
    assert result.details["key"] == "not configured"
    assert source.health_check.key_env_var in result.status
    if source.requires_key:
        assert result.details["reachable"] == "not checked"
        assert not [c for c in calls if c["url"].startswith(source.health_check.endpoint)]


@pytest.mark.parametrize("source", KEYED, ids=lambda s: s.key)
def test_a_rejected_key_is_its_own_answer(monkeypatch, source):
    install_fake_session(monkeypatch, _rejected)

    result = health.check_source_health(source)

    assert (result.verdict, result.ok) == (health.KEY_REJECTED, False)
    assert result.details["reachable"] == "yes"
    assert result.details["key"] == "configured, rejected"
    assert KEY not in "\n".join(result.to_lines())


@pytest.mark.parametrize("status", [401, 403])
@pytest.mark.parametrize("source", KEYED, ids=lambda s: s.key)
def test_401_and_403_reject_the_key(monkeypatch, source, status):
    install_fake_session(monkeypatch, lambda url: FakeResponse("no", status=status))

    result = health.check_source_health(source)

    assert result.verdict == health.KEY_REJECTED
    assert result.details["http_status"] == status
    assert result.details["error_class"] == "StatusError"


def test_an_unreachable_host_is_its_own_answer(monkeypatch):
    for result in _check_all(monkeypatch, _unreachable):
        assert (result.verdict, result.ok) == (health.UNREACHABLE, False)
        assert result.details["reachable"] == "no"
        assert result.details["error_class"] == "ConnectionError"
        assert "http_status" not in result.details
        assert "rejected" not in result.details["key"]
        assert KEY not in "\n".join(result.to_lines())


@pytest.mark.parametrize("body", ["<html>maintenance</html>", "{}", "[]", ""])
def test_an_unreadable_success_is_unknown(monkeypatch, body):
    for result in _check_all(monkeypatch, lambda url: FakeResponse(body)):
        assert (result.verdict, result.ok) == (health.UNKNOWN, False), result.to_lines()
        assert result.details["key"] != "configured, accepted"


@pytest.mark.parametrize("status", [429, 500])
def test_rate_limit_and_server_error_are_unknown(monkeypatch, status):
    for result in _check_all(monkeypatch, lambda url: FakeResponse("", status=status)):
        assert result.verdict == health.UNKNOWN, result.to_lines()
        assert result.details["http_status"] == status


def test_a_dead_data_host_is_not_hidden_by_an_accepted_key(monkeypatch):
    def respond(url):
        return _unreachable(url) if "fredgraph.csv" in url else _good(url)

    split = [r for r in _check_all(monkeypatch, respond) if "data_reachable" in r.details]

    assert len(split) == 1
    assert split[0].verdict == health.UNREACHABLE
    assert split[0].details["key"] == "configured, accepted"
    assert split[0].details["data_reachable"] == "no"


def test_every_probe_declares_who_is_asking_and_skips_the_cache(monkeypatch):
    def respond(url):
        response = _good(url)
        response.headers["ETag"] = '"abc"'
        return response

    calls = install_fake_session(monkeypatch, respond)
    for _ in range(2):
        health.check_all_sources()

    assert len(calls) == 10
    for call in calls:
        # "ReEquity/1.0 (+url)" for every source but SEC, which refuses that
        # and gets SEC's own form, "ReEquity you@example.org" (bd ReEquity-6ib).
        assert call["headers"]["User-Agent"].startswith("ReEquity")
        assert "If-None-Match" not in call["headers"]


def test_nothing_is_requested_until_the_button_is_pressed(monkeypatch):
    calls = install_fake_session(monkeypatch, _good)
    app = Dash(__name__)
    app.layout = build_source_health_layout()
    register_source_health_callbacks(app)

    for clicks in (None, 0):
        with pytest.raises(PreventUpdate):
            run_source_health(clicks)
    assert calls == []

    (spec,) = app._callback_list
    assert spec["prevent_initial_call"] is True
    assert [dep["id"] for dep in spec["inputs"]] == [RUN_BUTTON_ID]
    assert spec["output"].startswith(RESULTS_ID)

    assert "Last run:" in str(run_source_health(1))
    assert calls


@pytest.mark.parametrize(
    "respond, unset, verdict",
    [
        (_good, True, health.NO_KEY),
        (_rejected, False, health.KEY_REJECTED),
        (_unreachable, False, health.UNREACHABLE),
    ],
)
def test_each_answer_renders_distinctly(monkeypatch, respond, unset, verdict):
    if unset:
        for source in KEYED:
            monkeypatch.delenv(source.health_check.key_env_var)
    install_fake_session(monkeypatch, respond)

    rendered = str(run_source_health(1))

    others = {health.NO_KEY, health.KEY_REJECTED, health.UNREACHABLE} - {verdict}
    assert f"children='{verdict}'" in rendered
    assert not [other for other in others if f"children='{other}'" in rendered]
