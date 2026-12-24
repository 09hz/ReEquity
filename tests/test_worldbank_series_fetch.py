"""The one World Bank fetch path: order, paging, identity, errors.

bd ReEquity-liz.11 slice B. Entirely offline -- ``transport.read_url`` is the
single HTTP seam and every test replaces it.

PROVENANCE. ``REAL_PAGE`` below is a REAL response, captured verbatim from
``api.worldbank.org/v2/country/USA/indicator/NY.GDP.MKTP.CD`` on 2026-12-22
(trimmed to three rows, nothing else altered), so the field names, the
two-element envelope and the newest-first ordering are observed facts rather
than assumptions. The multi-page and error fixtures are hand-built in that same
observed shape.
"""

from __future__ import annotations

import json
from typing import Any

import pytest

from services.research.series import (
    EconomicSeries,
    WorldBankSeriesError,
    clear_worldbank_cache,
    fetch_worldbank_series,
)
from services.research.series import transport, worldbank_series

#: Captured from the live API. Newest first, note the string "date" and the
#: numeric "value" -- and that "unit" is empty, which is normal there.
REAL_PAGE = (
    '[{"page":1,"pages":1,"per_page":3,"total":66,"sourceid":"2","lastupdated":"2026-12-16"},'
    '[{"indicator":{"id":"NY.GDP.MKTP.CD","value":"GDP (current US$)"},'
    '"country":{"id":"US","value":"United States"},"countryiso3code":"USA","date":"2025",'
    '"value":30769700000000,"unit":"","obs_status":"","decimal":0},'
    '{"indicator":{"id":"NY.GDP.MKTP.CD","value":"GDP (current US$)"},'
    '"country":{"id":"US","value":"United States"},"countryiso3code":"USA","date":"2024",'
    '"value":29298013000000,"unit":"","obs_status":"","decimal":0},'
    '{"indicator":{"id":"NY.GDP.MKTP.CD","value":"GDP (current US$)"},'
    '"country":{"id":"US","value":"United States"},"countryiso3code":"USA","date":"2023",'
    '"value":27811517000000,"unit":"","obs_status":"","decimal":0}]]'
)


@pytest.fixture(autouse=True)
def _no_cache_between_tests():
    clear_worldbank_cache()
    yield
    clear_worldbank_cache()


def _stub(monkeypatch, bodies: list[str]) -> list[str]:
    """Serve one body per call, in order, and record the URLs."""
    seen: list[str] = []
    queue = list(bodies)

    def _fake_read(url, *, accept, timeout_seconds=12.0, data=None, content_type=""):
        seen.append(url)
        return queue.pop(0) if len(queue) > 1 else queue[0]

    monkeypatch.setattr(worldbank_series, "read_url", _fake_read)
    return seen


# --------------------------------------------------------------------------
# the ascending-order boundary
# --------------------------------------------------------------------------

def test_newest_first_rows_come_back_ascending(monkeypatch) -> None:
    """Against the real captured response, which really is newest-first."""
    _stub(monkeypatch, [REAL_PAGE])
    series = fetch_worldbank_series("NY.GDP.MKTP.CD", cache_ttl_seconds=0)

    assert isinstance(series, EconomicSeries)
    assert series.dates == ("2023-01-01", "2024-01-01", "2025-01-01")
    assert series.values == (27811517000000.0, 29298013000000.0, 30769700000000.0)
    assert series.source == "World Bank"
    assert series.title == "GDP (current US$)"


def test_an_annual_date_becomes_the_first_day_of_the_year(monkeypatch) -> None:
    _stub(monkeypatch, [REAL_PAGE])
    series = fetch_worldbank_series("NY.GDP.MKTP.CD", cache_ttl_seconds=0)
    assert series.dates[-1] == "2025-01-01"
    assert series.frequency == "A"


def test_a_limit_keeps_the_last_observations_still_ascending(monkeypatch) -> None:
    _stub(monkeypatch, [REAL_PAGE])
    series = fetch_worldbank_series("NY.GDP.MKTP.CD", limit=2, cache_ttl_seconds=0)
    assert series.dates == ("2024-01-01", "2025-01-01")


def test_a_null_value_is_skipped_rather_than_charted_as_zero(monkeypatch) -> None:
    """Most countries report nothing for most years; null is not zero."""
    body = json.dumps(
        [
            {"page": 1, "pages": 1},
            [
                {"indicator": {"value": "GDP"}, "date": "2025", "value": None},
                {"indicator": {"value": "GDP"}, "date": "2024", "value": 2.0},
                {"indicator": {"value": "GDP"}, "date": "2023", "value": 1.0},
            ],
        ]
    )
    _stub(monkeypatch, [body])
    series = fetch_worldbank_series("NY.GDP.MKTP.CD", cache_ttl_seconds=0)
    assert series.dates == ("2023-01-01", "2024-01-01")
    assert 0.0 not in series.values


def test_quarterly_and_monthly_dates_map_to_period_starts(monkeypatch) -> None:
    body = json.dumps(
        [
            {"page": 1, "pages": 1},
            [
                {"indicator": {"value": "Something"}, "date": "2025Q3", "value": 3.0},
                {"indicator": {"value": "Something"}, "date": "2025Q2", "value": 2.0},
                {"indicator": {"value": "Something"}, "date": "2025Q1", "value": 1.0},
            ],
        ]
    )
    _stub(monkeypatch, [body])
    series = fetch_worldbank_series("SOMETHING", cache_ttl_seconds=0)
    assert series.dates == ("2025-01-01", "2025-04-01", "2025-07-01")
    assert series.frequency == "Q"


# --------------------------------------------------------------------------
# paging
# --------------------------------------------------------------------------

def test_every_page_is_followed(monkeypatch) -> None:
    page_one = json.dumps(
        [
            {"page": 1, "pages": 2},
            [{"indicator": {"value": "GDP"}, "date": "2025", "value": 2.0}],
        ]
    )
    page_two = json.dumps(
        [
            {"page": 2, "pages": 2},
            [{"indicator": {"value": "GDP"}, "date": "2024", "value": 1.0}],
        ]
    )
    seen = _stub(monkeypatch, [page_one, page_two])
    series = fetch_worldbank_series("NY.GDP.MKTP.CD", cache_ttl_seconds=0)

    assert len(seen) == 2
    assert "page=1" in seen[0] and "page=2" in seen[1]
    assert series.dates == ("2024-01-01", "2025-01-01")


def test_a_single_page_is_not_followed_twice(monkeypatch) -> None:
    seen = _stub(monkeypatch, [REAL_PAGE])
    fetch_worldbank_series("NY.GDP.MKTP.CD", cache_ttl_seconds=0)
    assert len(seen) == 1


def test_a_runaway_page_count_stops_at_the_cap(monkeypatch) -> None:
    """A malformed ``pages`` must not loop forever."""
    body = json.dumps(
        [
            {"page": 1, "pages": 99999},
            [{"indicator": {"value": "GDP"}, "date": "2025", "value": 2.0}],
        ]
    )
    seen = _stub(monkeypatch, [body])
    fetch_worldbank_series("NY.GDP.MKTP.CD", cache_ttl_seconds=0)
    assert len(seen) == worldbank_series.MAX_PAGES


# --------------------------------------------------------------------------
# identity: indicator plus country
# --------------------------------------------------------------------------

def test_the_country_defaults_to_the_united_states(monkeypatch) -> None:
    seen = _stub(monkeypatch, [REAL_PAGE])
    series = fetch_worldbank_series("NY.GDP.MKTP.CD", cache_ttl_seconds=0)
    assert "/country/USA/" in seen[0]
    assert series.series_id == "USA/NY.GDP.MKTP.CD"


def test_a_combined_id_names_the_country(monkeypatch) -> None:
    """``SeriesFetcher`` passes one positional id, so this spelling must work."""
    seen = _stub(monkeypatch, [REAL_PAGE])
    series = fetch_worldbank_series("DEU/NY.GDP.MKTP.CD", cache_ttl_seconds=0)
    assert "/country/DEU/" in seen[0]
    assert series.series_id == "DEU/NY.GDP.MKTP.CD"


def test_two_countries_do_not_share_a_cache_entry(monkeypatch) -> None:
    seen = _stub(monkeypatch, [REAL_PAGE])
    fetch_worldbank_series("USA/NY.GDP.MKTP.CD", cache_ttl_seconds=600)
    fetch_worldbank_series("DEU/NY.GDP.MKTP.CD", cache_ttl_seconds=600)
    assert len(seen) == 2


def test_two_answers_to_the_country_question_are_refused(monkeypatch) -> None:
    seen = _stub(monkeypatch, [REAL_PAGE])
    with pytest.raises(ValueError) as caught:
        fetch_worldbank_series("DEU/NY.GDP.MKTP.CD", country="USA", cache_ttl_seconds=0)
    assert "two answers to the same question" in str(caught.value)
    assert seen == []


# --------------------------------------------------------------------------
# failure
# --------------------------------------------------------------------------

def test_a_rejected_indicator_raises_with_the_api_message(monkeypatch) -> None:
    body = json.dumps(
        [{"message": [{"id": "120", "key": "Invalid value", "value": "The provided parameter value is not valid"}]}]
    )
    _stub(monkeypatch, [body])
    with pytest.raises(WorldBankSeriesError) as caught:
        fetch_worldbank_series("NOPE", cache_ttl_seconds=0)
    assert "not valid" in str(caught.value)


def test_an_indicator_a_country_does_not_report_raises(monkeypatch) -> None:
    """``total: 0`` with a null rows element is the API's "nothing here"."""
    body = json.dumps([{"page": 1, "pages": 0, "total": 0}, None])
    _stub(monkeypatch, [body])
    with pytest.raises(WorldBankSeriesError) as caught:
        fetch_worldbank_series("NY.GDP.MKTP.CD", country="ATA", cache_ttl_seconds=0)
    assert "ATA" in str(caught.value)


def test_a_body_that_is_not_json_names_the_source(monkeypatch) -> None:
    _stub(monkeypatch, ["<html>503</html>"])
    with pytest.raises(WorldBankSeriesError) as caught:
        fetch_worldbank_series("NY.GDP.MKTP.CD", cache_ttl_seconds=0)
    assert "World Bank returned a body that is not JSON" in str(caught.value)


def test_an_empty_indicator_is_refused(monkeypatch) -> None:
    seen = _stub(monkeypatch, [REAL_PAGE])
    with pytest.raises(ValueError):
        fetch_worldbank_series("  ", cache_ttl_seconds=0)
    assert seen == []


# --------------------------------------------------------------------------
# caching and identity headers
# --------------------------------------------------------------------------

def test_a_cached_indicator_is_served_without_a_second_request(monkeypatch) -> None:
    seen = _stub(monkeypatch, [REAL_PAGE])
    fetch_worldbank_series("NY.GDP.MKTP.CD", cache_ttl_seconds=600)
    fetch_worldbank_series("NY.GDP.MKTP.CD", cache_ttl_seconds=600)
    assert len(seen) == 1


def test_clearing_the_cache_forces_a_refetch(monkeypatch) -> None:
    seen = _stub(monkeypatch, [REAL_PAGE])
    fetch_worldbank_series("NY.GDP.MKTP.CD", cache_ttl_seconds=600)
    clear_worldbank_cache()
    fetch_worldbank_series("NY.GDP.MKTP.CD", cache_ttl_seconds=600)
    assert len(seen) == 2


def test_the_fetcher_sends_identity_headers(monkeypatch) -> None:
    """``urlopen`` replaced, not ``read_url`` -- so the header is really built."""
    from services.research.http_identity import DEFAULT_USER_AGENT

    captured: dict[str, Any] = {}

    class _Response:
        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

        def read(self):
            return REAL_PAGE.encode("utf-8")

    def _fake_urlopen(request, timeout=None):
        captured["headers"] = dict(request.headers)
        return _Response()

    monkeypatch.setattr(transport, "urlopen", _fake_urlopen)
    fetch_worldbank_series("NY.GDP.MKTP.CD", cache_ttl_seconds=0)
    assert captured["headers"]["User-agent"] == DEFAULT_USER_AGENT
