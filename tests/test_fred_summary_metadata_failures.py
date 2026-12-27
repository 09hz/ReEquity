"""What a FRED summary reports when series METADATA cannot be had (bd ReEquity-5nm).

``summarize_fred_series`` asks FRED for a series' metadata before its
observations. The happy path -- title, units and long-form frequency reaching
the brief -- is pinned by ``tests/test_fred_research_brief_is_stable.py``. This
file pins the failure paths, which that golden does not reach:

* FRED answers 200 with its JSON error body (``error_code``/``error_message``);
* FRED answers with no ``seriess`` entry for the id;
* FRED answers with an HTTP error status;
* no key is configured at all.

In every case the summary carries an ``error`` string, keeps the caller's
title, and reports no observations -- a metadata failure is not papered over
with numbers. Written and run against the code BEFORE bd ReEquity-5nm folded
``fred_connector.fetch_series_metadata`` into ``services.research.series``, so a
pass afterwards is evidence, not a regenerated expectation.

No network: the shared HTTP client's session is a fake.
"""

from __future__ import annotations

import json
from urllib.parse import parse_qs, urlsplit

import pytest
from fake_http import FakeResponse, install_fake_session

from services.research import fred_connector
from services.research.series import clear_series_cache

CSV_BODY = "observation_date,DGS10\n2025-12-23,4.18\n2025-12-24,4.13\n"


@pytest.fixture(autouse=True)
def _fresh_series_cache():
    clear_series_cache()
    yield
    clear_series_cache()


def _fred(metadata_response: FakeResponse):
    def respond(url: str) -> FakeResponse:
        path = urlsplit(url).path
        if path.endswith("/graph/fredgraph.csv"):
            return FakeResponse(CSV_BODY)
        if path.endswith("/fred/series/observations"):
            raise AssertionError("observations are fetched through fredgraph.csv")
        if path.endswith("/fred/series"):
            return metadata_response
        raise AssertionError(f"unexpected request: {url}")

    return respond


def _assert_failed_summary(summary, *, error: str) -> None:
    assert summary.series_id == "DGS10"
    assert summary.title == "Caller title"
    assert summary.units == ""
    assert summary.frequency == ""
    assert summary.latest_date is None
    assert summary.latest_value is None
    assert summary.observation_count == 0
    assert summary.error == error


def test_a_fred_error_body_becomes_the_summary_error(monkeypatch) -> None:
    body = json.dumps(
        {"error_code": 400, "error_message": "Bad Request. The series does not exist."}
    )
    calls = install_fake_session(monkeypatch, _fred(FakeResponse(body)))

    summary = fred_connector.summarize_fred_series("dgs10", title="Caller title", api_key="k")

    _assert_failed_summary(
        summary, error="FRED API error 400: Bad Request. The series does not exist."
    )
    assert [urlsplit(call["url"]).path for call in calls] == ["/fred/series"], (
        "observations must not be fetched once metadata has failed"
    )


def test_no_seriess_entry_becomes_the_summary_error(monkeypatch) -> None:
    install_fake_session(monkeypatch, _fred(FakeResponse(json.dumps({"seriess": []}))))

    summary = fred_connector.summarize_fred_series("DGS10", title="Caller title", api_key="k")

    _assert_failed_summary(summary, error="No FRED metadata returned for DGS10.")


def test_an_http_error_status_becomes_the_summary_error(monkeypatch) -> None:
    install_fake_session(monkeypatch, _fred(FakeResponse("Bad Request", status=400)))

    summary = fred_connector.summarize_fred_series("DGS10", title="Caller title", api_key="k")

    assert summary.error and summary.error.startswith(
        "HTTP 400 from https://api.stlouisfed.org/fred/series?"
    )
    _assert_failed_summary(summary, error=summary.error)


def test_no_key_becomes_the_summary_error_without_a_request(monkeypatch) -> None:
    monkeypatch.delenv("FRED_API_KEY", raising=False)
    calls = install_fake_session(monkeypatch, _fred(FakeResponse("{}")))

    summary = fred_connector.summarize_fred_series("DGS10", title="Caller title")

    _assert_failed_summary(summary, error="FRED_API_KEY is not configured.")
    assert calls == []


def test_the_metadata_request_sends_the_key_the_id_and_json(monkeypatch) -> None:
    metadata = {
        "seriess": [
            {
                "id": "DGS10",
                "title": "T",
                "units": "Percent",
                "frequency": "Daily",
                "frequency_short": "D",
            }
        ]
    }
    calls = install_fake_session(monkeypatch, _fred(FakeResponse(json.dumps(metadata))))

    summary = fred_connector.summarize_fred_series("dgs10", api_key="k", timeout_seconds=3)

    assert summary.error is None
    assert (summary.title, summary.units, summary.frequency) == ("T", "Percent", "Daily")
    request = next(call for call in calls if urlsplit(call["url"]).path == "/fred/series")
    query = {key: values[-1] for key, values in parse_qs(urlsplit(request["url"]).query).items()}
    assert query == {"api_key": "k", "series_id": "DGS10", "file_type": "json"}
    assert request["headers"]["Accept"] == "application/json"
    assert request["timeout"] == 3.0
