"""The one BLS fetch path: order, frequency, keyless, quota, batching.

bd ReEquity-liz.11 slice B. Entirely offline: ``transport.read_url`` is the
single HTTP seam for every slice B fetcher and every test here replaces it.

HONEST PROVENANCE OF THESE FIXTURES. ``BLS_SUCCESS`` is a hand-written body in
the documented v2 shape, NOT a captured real response. BLS's keyless daily
quota was already spent from this machine's address when slice B was written,
so a successful call could not be observed; ``BLS_QUOTA_SPENT`` below IS a real
captured response, byte for byte what api.bls.gov returned. The success shape
matches what ``bls_newsroom_adapter`` has parsed in production since before
this slice, which is the best evidence available -- but it is not the same as
having seen it.
"""

from __future__ import annotations

import json
from typing import Any

import pytest

from services.research.series import (
    BlsSeriesError,
    EconomicSeries,
    clear_bls_cache,
    fetch_bls_series,
    fetch_bls_series_batch,
)
from services.research.series import bls_series, transport


def _series(series_id: str, rows: list[tuple[str, str, str]]) -> dict[str, Any]:
    """BLS answers newest-first; these fixtures are built that way on purpose."""
    return {
        "seriesID": series_id,
        "data": [
            {"year": year, "period": period, "periodName": "", "value": value, "footnotes": [{}]}
            for year, period, value in rows
        ],
    }


BLS_SUCCESS = json.dumps(
    {
        "status": "REQUEST_SUCCEEDED",
        "responseTime": 180,
        "message": [],
        "Results": {
            "series": [
                _series(
                    "LNS14000000",
                    [
                        ("2025", "M04", "4.4"),
                        ("2025", "M03", "4.3"),
                        ("2025", "M02", "4.1"),
                        ("2025", "M01", "4.0"),
                    ],
                )
            ]
        },
    }
)

#: Captured verbatim from api.bls.gov on 2026-12-22 with no registration key.
BLS_QUOTA_SPENT = (
    '{"status":"REQUEST_NOT_PROCESSED","responseTime":0,"message":["Request could not be '
    'serviced, as the daily threshold for total number of requests allocated to the user '
    'with registration key  has been reached."],"Results":{}}'
)


@pytest.fixture(autouse=True)
def _no_cache_between_tests():
    clear_bls_cache()
    yield
    clear_bls_cache()


def _stub(monkeypatch, body: str) -> list[dict[str, Any]]:
    seen: list[dict[str, Any]] = []

    def _fake_read(url, *, accept, timeout_seconds=12.0, data=None, content_type=""):
        seen.append(
            {
                "url": url,
                "accept": accept,
                "data": json.loads(data.decode("utf-8")) if data else None,
                "content_type": content_type,
            }
        )
        return body

    monkeypatch.setattr(bls_series, "read_url", _fake_read)
    return seen


# --------------------------------------------------------------------------
# the ascending-order boundary
# --------------------------------------------------------------------------

def test_newest_first_rows_come_back_ascending(monkeypatch) -> None:
    """The boundary this lane exists to get right.

    BLS answers newest-first. ``EconomicSeries`` refuses anything but ascending,
    so the sort has to happen HERE -- not by relaxing the invariant.
    """
    _stub(monkeypatch, BLS_SUCCESS)
    series = fetch_bls_series("LNS14000000", cache_ttl_seconds=0)

    assert isinstance(series, EconomicSeries)
    assert series.dates == ("2025-01-01", "2025-02-01", "2025-03-01", "2025-04-01")
    assert series.values == (4.0, 4.1, 4.3, 4.4)
    assert series.last_observation is not None
    assert series.last_observation.value == 4.4


def test_a_limit_keeps_the_last_observations_still_ascending(monkeypatch) -> None:
    _stub(monkeypatch, BLS_SUCCESS)
    series = fetch_bls_series("LNS14000000", limit=2, cache_ttl_seconds=0)
    assert series.dates == ("2025-03-01", "2025-04-01")
    assert series.values == (4.3, 4.4)


def test_a_repeated_period_collapses_to_the_later_row(monkeypatch) -> None:
    """A revision inside one response must not become a duplicate date."""
    body = json.dumps(
        {
            "status": "REQUEST_SUCCEEDED",
            "Results": {
                "series": [
                    _series(
                        "LNS14000000",
                        [("2025", "M02", "4.2"), ("2025", "M02", "4.1"), ("2025", "M01", "4.0")],
                    )
                ]
            },
        }
    )
    _stub(monkeypatch, body)
    series = fetch_bls_series("LNS14000000", cache_ttl_seconds=0)
    assert series.dates == ("2025-01-01", "2025-02-01")
    assert len(series.observations) == 2


# --------------------------------------------------------------------------
# periods and frequency
# --------------------------------------------------------------------------

def test_a_monthly_period_becomes_the_first_day_of_that_month(monkeypatch) -> None:
    _stub(monkeypatch, BLS_SUCCESS)
    series = fetch_bls_series("LNS14000000", cache_ttl_seconds=0)
    assert series.dates[2] == "2025-03-01"
    assert series.frequency == "M"


def test_quarterly_periods_map_to_quarter_starts_and_frequency_q(monkeypatch) -> None:
    body = json.dumps(
        {
            "status": "REQUEST_SUCCEEDED",
            "Results": {
                "series": [
                    _series(
                        "PRS85006092",
                        [("2025", "Q03", "2.0"), ("2025", "Q02", "1.5"), ("2025", "Q01", "1.0")],
                    )
                ]
            },
        }
    )
    _stub(monkeypatch, body)
    series = fetch_bls_series("PRS85006092", cache_ttl_seconds=0)
    assert series.dates == ("2025-01-01", "2025-04-01", "2025-07-01")
    assert series.frequency == "Q"


def test_an_annual_average_row_is_dropped_rather_than_duplicating_january(monkeypatch) -> None:
    """``M13`` is an annual average BLS mixes into monthly data.

    Keeping it would put a second observation on 2025-01-01 and the model would
    reject the whole series -- correctly. It is dropped at the boundary.
    """
    body = json.dumps(
        {
            "status": "REQUEST_SUCCEEDED",
            "Results": {
                "series": [
                    _series(
                        "CUSR0000SA0",
                        [
                            ("2025", "M13", "319.0"),
                            ("2025", "M02", "321.0"),
                            ("2025", "M01", "320.0"),
                        ],
                    )
                ]
            },
        }
    )
    _stub(monkeypatch, body)
    series = fetch_bls_series("CUSR0000SA0", cache_ttl_seconds=0)
    assert series.dates == ("2025-01-01", "2025-02-01")
    assert 319.0 not in series.values


def test_semiannual_data_reports_no_frequency_rather_than_a_neighbour(monkeypatch) -> None:
    """There is no correct semiannual lag among (D, W, M, Q, A).

    "" makes ``transforms.yoy`` raise instead of silently comparing the wrong
    two observations, which is the whole reason the frequency vocabulary is
    closed.
    """
    from services.research.series import yoy

    body = json.dumps(
        {
            "status": "REQUEST_SUCCEEDED",
            "Results": {
                "series": [
                    _series(
                        "SEMIANNUAL",
                        [("2025", "S02", "2.0"), ("2025", "S01", "1.0"), ("2024", "S02", "0.5")],
                    )
                ]
            },
        }
    )
    _stub(monkeypatch, body)
    series = fetch_bls_series("SEMIANNUAL", cache_ttl_seconds=0)
    assert series.dates == ("2024-07-01", "2025-01-01", "2025-07-01")
    assert series.frequency == ""
    with pytest.raises(ValueError):
        yoy(series)


# --------------------------------------------------------------------------
# keys, quota and failure
# --------------------------------------------------------------------------

def test_a_keyless_install_still_gets_every_observation(monkeypatch) -> None:
    """The headline guarantee, same as FRED's: no key, full data."""
    seen = _stub(monkeypatch, BLS_SUCCESS)
    series = fetch_bls_series("LNS14000000", cache_ttl_seconds=0)

    assert len(seen) == 1
    assert "registrationkey" not in seen[0]["data"]
    assert "catalog" not in seen[0]["data"]
    assert len(series.observations) == 4


def test_a_key_is_sent_as_a_registration_key_and_asks_for_the_catalog(monkeypatch) -> None:
    seen = _stub(monkeypatch, BLS_SUCCESS)
    fetch_bls_series("LNS14000000", api_key="secret-key", cache_ttl_seconds=0)
    assert seen[0]["data"]["registrationkey"] == "secret-key"
    assert seen[0]["data"]["catalog"] is True


def test_the_request_is_a_post_of_json(monkeypatch) -> None:
    seen = _stub(monkeypatch, BLS_SUCCESS)
    fetch_bls_series("LNS14000000", cache_ttl_seconds=0)
    assert seen[0]["content_type"] == "application/json"
    assert seen[0]["data"]["seriesid"] == ["LNS14000000"]


def test_a_spent_keyless_quota_is_a_catchable_error_not_an_empty_series(monkeypatch) -> None:
    """Against the REAL captured response -- this one was observed."""
    _stub(monkeypatch, BLS_QUOTA_SPENT)
    with pytest.raises(BlsSeriesError) as caught:
        fetch_bls_series("LNS14000000", cache_ttl_seconds=0)
    assert "daily threshold" in str(caught.value)
    assert isinstance(caught.value, RuntimeError)


def test_a_body_that_is_not_json_names_the_source(monkeypatch) -> None:
    _stub(monkeypatch, "<html>502 Bad Gateway</html>")
    with pytest.raises(BlsSeriesError) as caught:
        fetch_bls_series("LNS14000000", cache_ttl_seconds=0)
    assert "BLS returned a body that is not JSON" in str(caught.value)


def test_a_series_with_no_rows_raises_rather_than_returning_empty(monkeypatch) -> None:
    body = json.dumps({"status": "REQUEST_SUCCEEDED", "Results": {"series": []}})
    _stub(monkeypatch, body)
    with pytest.raises(BlsSeriesError) as caught:
        fetch_bls_series("LNS14000000", cache_ttl_seconds=0)
    assert "LNS14000000" in str(caught.value)


# --------------------------------------------------------------------------
# batching and caching -- the quota is the reason both exist
# --------------------------------------------------------------------------

def test_a_batch_of_series_travels_in_one_request(monkeypatch) -> None:
    """Keyless BLS allows ~25 requests a DAY. Six series must cost one."""
    body = json.dumps(
        {
            "status": "REQUEST_SUCCEEDED",
            "Results": {
                "series": [
                    _series("LNS14000000", [("2025", "M02", "4.1"), ("2025", "M01", "4.0")]),
                    _series("CUSR0000SA0", [("2025", "M02", "321.0"), ("2025", "M01", "320.0")]),
                ]
            },
        }
    )
    seen = _stub(monkeypatch, body)
    fetched = fetch_bls_series_batch(["LNS14000000", "CUSR0000SA0"], cache_ttl_seconds=0)

    assert len(seen) == 1, "a batch must not become one request per series"
    assert sorted(fetched) == ["CUSR0000SA0", "LNS14000000"]
    assert fetched["LNS14000000"].values == (4.0, 4.1)


def test_a_batch_omits_a_series_bls_had_nothing_for(monkeypatch) -> None:
    """Omitted, never an empty series: "no data" must not read as zero."""
    body = json.dumps(
        {
            "status": "REQUEST_SUCCEEDED",
            "Results": {
                "series": [
                    _series("LNS14000000", [("2025", "M01", "4.0"), ("2024", "M12", "4.1")]),
                    {"seriesID": "WPUFD4", "data": []},
                ]
            },
        }
    )
    _stub(monkeypatch, body)
    fetched = fetch_bls_series_batch(["LNS14000000", "WPUFD4"], cache_ttl_seconds=0)
    assert sorted(fetched) == ["LNS14000000"]


def test_a_cached_series_is_served_without_a_second_request(monkeypatch) -> None:
    seen = _stub(monkeypatch, BLS_SUCCESS)
    first = fetch_bls_series("LNS14000000", cache_ttl_seconds=600)
    second = fetch_bls_series("LNS14000000", cache_ttl_seconds=600)
    assert len(seen) == 1
    assert first.values == second.values


def test_clearing_the_cache_forces_a_refetch(monkeypatch) -> None:
    seen = _stub(monkeypatch, BLS_SUCCESS)
    fetch_bls_series("LNS14000000", cache_ttl_seconds=600)
    clear_bls_cache()
    fetch_bls_series("LNS14000000", cache_ttl_seconds=600)
    assert len(seen) == 2


def test_one_request_fills_the_cache_for_every_series_in_it(monkeypatch) -> None:
    """The quota reason again: a later single-series ask must not re-request."""
    body = json.dumps(
        {
            "status": "REQUEST_SUCCEEDED",
            "Results": {
                "series": [
                    _series("LNS14000000", [("2025", "M02", "4.1"), ("2025", "M01", "4.0")]),
                    _series("CUSR0000SA0", [("2025", "M02", "321.0"), ("2025", "M01", "320.0")]),
                ]
            },
        }
    )
    seen = _stub(monkeypatch, body)
    fetch_bls_series_batch(["LNS14000000", "CUSR0000SA0"], cache_ttl_seconds=600, start_year=2025, end_year=2025)
    fetch_bls_series("CUSR0000SA0", cache_ttl_seconds=600, start_year=2025, end_year=2025)
    assert len(seen) == 1


# --------------------------------------------------------------------------
# argument validation
# --------------------------------------------------------------------------

def test_too_many_series_is_refused_before_the_request(monkeypatch) -> None:
    seen = _stub(monkeypatch, BLS_SUCCESS)
    with pytest.raises(ValueError) as caught:
        fetch_bls_series_batch([f"SERIES{n:04d}" for n in range(26)], cache_ttl_seconds=0)
    assert "at most 25 series" in str(caught.value)
    assert seen == []


def test_an_empty_series_id_is_refused(monkeypatch) -> None:
    seen = _stub(monkeypatch, BLS_SUCCESS)
    with pytest.raises(ValueError):
        fetch_bls_series("   ", cache_ttl_seconds=0)
    assert seen == []


def test_a_zero_limit_is_refused(monkeypatch) -> None:
    _stub(monkeypatch, BLS_SUCCESS)
    with pytest.raises(ValueError) as caught:
        fetch_bls_series("LNS14000000", limit=0, cache_ttl_seconds=0)
    assert "at least 1" in str(caught.value)


def test_more_than_twenty_years_is_refused_before_the_request(monkeypatch) -> None:
    seen = _stub(monkeypatch, BLS_SUCCESS)
    with pytest.raises(ValueError) as caught:
        fetch_bls_series("LNS14000000", start_year=1990, end_year=2025, cache_ttl_seconds=0)
    assert "at most 20 years" in str(caught.value)
    assert seen == []


def test_the_fetcher_sends_identity_headers(monkeypatch) -> None:
    """Not a stub of ``read_url`` -- the real one, with ``urlopen`` replaced.

    Stubbing ``read_url`` would pass whether or not a User-Agent was ever set,
    which is the exact way BLS came to receive ``python-requests/x.y``.
    """
    from services.research.http_identity import DEFAULT_USER_AGENT

    captured: dict[str, Any] = {}

    class _Response:
        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

        def read(self):
            return BLS_SUCCESS.encode("utf-8")

    def _fake_urlopen(request, timeout=None):
        captured["headers"] = dict(request.headers)
        captured["method"] = request.get_method()
        return _Response()

    monkeypatch.setattr(transport, "urlopen", _fake_urlopen)
    fetch_bls_series("LNS14000000", cache_ttl_seconds=0)

    assert captured["headers"]["User-agent"] == DEFAULT_USER_AGENT
    assert captured["method"] == "POST"
