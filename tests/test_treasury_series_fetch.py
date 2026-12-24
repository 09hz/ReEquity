"""The one Treasury fetch path: Fiscal Data, ordering, paging, ambiguity.

bd ReEquity-liz.11 slice B. Entirely offline -- ``transport.read_url`` is the
single HTTP seam and every test replaces it.

PROVENANCE. ``REAL_PAGE`` and ``REAL_NOT_FOUND`` are REAL responses, captured
verbatim from ``api.fiscaldata.treasury.gov`` on 2026-12-22 (the data array
trimmed to two rows; the ``meta`` block's label map and the ``links`` envelope
are as returned). So the field names, the ``total-pages`` key, the string-typed
amounts and the fact that a wrong endpoint path answers with the bare text
``Not Found`` rather than JSON are observed, not assumed. The multi-row-per-date
fixture is hand-built in that shape.
"""

from __future__ import annotations

import json
from typing import Any

import pytest

from services.research.series import (
    EconomicSeries,
    TreasurySeriesError,
    clear_treasury_cache,
    fetch_treasury_series,
)
from services.research.series import transport, treasury_series

#: Captured live. Note the amounts are STRINGS and ``meta`` carries the labels
#: this module uses as the series title.
REAL_PAGE = json.dumps(
    {
        "data": [
            {"record_date": "1993-04-01", "tot_pub_debt_out_amt": "4225873987843.44"},
            {"record_date": "1993-04-02", "tot_pub_debt_out_amt": "4233931445349.25"},
        ],
        "meta": {
            "count": 2,
            "labels": {
                "record_date": "Record Date",
                "tot_pub_debt_out_amt": "Total Public Debt Outstanding",
            },
            "total-count": 8459,
            "total-pages": 1,
        },
        "links": {"self": "&page%5Bnumber%5D=1", "next": None, "last": "&page%5Bnumber%5D=1"},
    }
)

#: Captured live: a wrong endpoint path is plain text, not a JSON error object.
REAL_NOT_FOUND = "Not Found"


@pytest.fixture(autouse=True)
def _no_cache_between_tests():
    clear_treasury_cache()
    yield
    clear_treasury_cache()


def _stub(monkeypatch, bodies: list[str]) -> list[str]:
    seen: list[str] = []
    queue = list(bodies)

    def _fake_read(url, *, accept, timeout_seconds=12.0, data=None, content_type=""):
        seen.append(url)
        return queue.pop(0) if len(queue) > 1 else queue[0]

    monkeypatch.setattr(treasury_series, "read_url", _fake_read)
    return seen


# --------------------------------------------------------------------------
# the ascending-order boundary
# --------------------------------------------------------------------------

def test_rows_come_back_ascending_whatever_order_they_arrived_in(monkeypatch) -> None:
    """The query asks for ascending, but the boundary does not trust it.

    ``sort=-record_date`` is what every existing Treasury URL in this repo
    uses, so a descending response is one query-string edit away.
    """
    descending = json.dumps(
        {
            "data": [
                {"record_date": "2026-12-21", "tot_pub_debt_out_amt": "40866811799353.39"},
                {"record_date": "2026-12-18", "tot_pub_debt_out_amt": "40858694366824.34"},
                {"record_date": "2026-12-17", "tot_pub_debt_out_amt": "40859375553777.73"},
            ],
            "meta": {"total-pages": 1, "labels": {}},
        }
    )
    _stub(monkeypatch, [descending])
    series = fetch_treasury_series("debt_to_penny", cache_ttl_seconds=0)

    assert isinstance(series, EconomicSeries)
    assert series.dates == ("2026-12-17", "2026-12-18", "2026-12-21")
    assert series.values[0] == 40859375553777.73


def test_a_real_captured_page_parses_with_its_label_as_the_title(monkeypatch) -> None:
    _stub(monkeypatch, [REAL_PAGE])
    series = fetch_treasury_series("debt_to_penny", cache_ttl_seconds=0)

    assert series.dates == ("1993-04-01", "1993-04-02")
    assert series.values == (4225873987843.44, 4233931445349.25)
    assert series.title == "Total Public Debt Outstanding"
    assert series.source == "Treasury Fiscal Data"
    assert series.series_id == "v2/accounting/od/debt_to_penny:tot_pub_debt_out_amt"


def test_a_limit_keeps_the_last_observations_still_ascending(monkeypatch) -> None:
    _stub(monkeypatch, [REAL_PAGE])
    series = fetch_treasury_series("debt_to_penny", limit=1, cache_ttl_seconds=0)
    assert series.dates == ("1993-04-02",)


def test_business_daily_spacing_reads_as_a_daily_frequency(monkeypatch) -> None:
    """Treasury's daily debt figures skip weekends: gaps of 1 and 3 days."""
    body = json.dumps(
        {
            "data": [
                {"record_date": "2026-12-17", "tot_pub_debt_out_amt": "1"},
                {"record_date": "2026-12-18", "tot_pub_debt_out_amt": "2"},
                {"record_date": "2026-12-21", "tot_pub_debt_out_amt": "3"},
            ],
            "meta": {"total-pages": 1, "labels": {}},
        }
    )
    _stub(monkeypatch, [body])
    series = fetch_treasury_series("debt_to_penny", cache_ttl_seconds=0)
    assert series.frequency == "D"


# --------------------------------------------------------------------------
# more than one row per date is an ambiguity, not a duplicate
# --------------------------------------------------------------------------

def test_several_values_for_one_date_raise_instead_of_silently_picking_one(monkeypatch) -> None:
    """``avg_interest_rates`` has a row per security type.

    Collapsing those to "the last one" would chart an arbitrary security as if
    it were the headline figure. It raises and says how to narrow it.
    """
    body = json.dumps(
        {
            "data": [
                {"record_date": "2026-11-30", "avg_interest_rate_amt": "4.125"},
                {"record_date": "2026-11-30", "avg_interest_rate_amt": "2.875"},
            ],
            "meta": {"total-pages": 1, "labels": {}},
        }
    )
    _stub(monkeypatch, [body])
    with pytest.raises(TreasurySeriesError) as caught:
        fetch_treasury_series("avg_interest_rates", cache_ttl_seconds=0)
    message = str(caught.value)
    assert "2026-11-30" in message
    assert "filters=" in message


def test_a_repeated_date_with_the_same_value_is_collapsed_quietly(monkeypatch) -> None:
    """Same number twice is a duplicated row, not two series."""
    body = json.dumps(
        {
            "data": [
                {"record_date": "2026-11-30", "avg_interest_rate_amt": "4.125"},
                {"record_date": "2026-11-30", "avg_interest_rate_amt": "4.125"},
                {"record_date": "2026-12-31", "avg_interest_rate_amt": "4.250"},
            ],
            "meta": {"total-pages": 1, "labels": {}},
        }
    )
    _stub(monkeypatch, [body])
    series = fetch_treasury_series("avg_interest_rates", cache_ttl_seconds=0)
    assert series.dates == ("2026-11-30", "2026-12-31")


def test_a_filter_is_passed_through_as_the_api_filter_parameter(monkeypatch) -> None:
    seen = _stub(monkeypatch, [REAL_PAGE])
    fetch_treasury_series(
        "debt_to_penny", filters="security_desc:eq:Treasury Notes", cache_ttl_seconds=0
    )
    assert "filter=security_desc" in seen[0]


def test_two_filters_of_one_endpoint_do_not_share_a_cache_entry(monkeypatch) -> None:
    seen = _stub(monkeypatch, [REAL_PAGE])
    fetch_treasury_series("debt_to_penny", filters="a:eq:1", cache_ttl_seconds=600)
    fetch_treasury_series("debt_to_penny", filters="a:eq:2", cache_ttl_seconds=600)
    assert len(seen) == 2


# --------------------------------------------------------------------------
# identity, paging and the request itself
# --------------------------------------------------------------------------

def test_only_the_date_and_the_requested_field_are_asked_for(monkeypatch) -> None:
    """A table has dozens of columns; asking for two keeps the pages small."""
    seen = _stub(monkeypatch, [REAL_PAGE])
    fetch_treasury_series("debt_to_penny", cache_ttl_seconds=0)
    assert "fields=record_date%2Ctot_pub_debt_out_amt" in seen[0]
    assert "sort=record_date" in seen[0]


def test_an_explicit_endpoint_and_field_pair_works(monkeypatch) -> None:
    seen = _stub(monkeypatch, [REAL_PAGE])
    series = fetch_treasury_series(
        "v2/accounting/od/debt_to_penny:tot_pub_debt_out_amt", cache_ttl_seconds=0
    )
    assert "v2/accounting/od/debt_to_penny?" in seen[0]
    assert series.series_id == "v2/accounting/od/debt_to_penny:tot_pub_debt_out_amt"


def test_every_page_is_followed(monkeypatch) -> None:
    page_one = json.dumps(
        {
            "data": [{"record_date": "2026-12-17", "tot_pub_debt_out_amt": "1"}],
            "meta": {"total-pages": 2, "labels": {}},
        }
    )
    page_two = json.dumps(
        {
            "data": [{"record_date": "2026-12-18", "tot_pub_debt_out_amt": "2"}],
            "meta": {"total-pages": 2, "labels": {}},
        }
    )
    seen = _stub(monkeypatch, [page_one, page_two])
    series = fetch_treasury_series("debt_to_penny", cache_ttl_seconds=0)
    assert len(seen) == 2
    assert "page%5Bnumber%5D=2" in seen[1]
    assert series.dates == ("2026-12-17", "2026-12-18")


def test_a_runaway_page_count_stops_at_the_cap(monkeypatch) -> None:
    body = json.dumps(
        {
            "data": [{"record_date": "2026-12-17", "tot_pub_debt_out_amt": "1"}],
            "meta": {"total-pages": 99999, "labels": {}},
        }
    )
    seen = _stub(monkeypatch, [body])
    fetch_treasury_series("debt_to_penny", cache_ttl_seconds=0)
    assert len(seen) == treasury_series.MAX_PAGES


# --------------------------------------------------------------------------
# failure and validation
# --------------------------------------------------------------------------

def test_a_wrong_endpoint_path_is_a_catchable_error(monkeypatch) -> None:
    """Against the REAL captured body: plain text ``Not Found``, not JSON."""
    _stub(monkeypatch, [REAL_NOT_FOUND])
    with pytest.raises(TreasurySeriesError) as caught:
        fetch_treasury_series("v2/accounting/od/nope:some_amt", cache_ttl_seconds=0)
    assert "not JSON" in str(caught.value)


def test_a_field_absent_from_every_row_names_what_was_returned(monkeypatch) -> None:
    body = json.dumps(
        {
            "data": [{"record_date": "2026-12-17", "other_amt": "1"}],
            "meta": {"total-pages": 1, "labels": {}},
        }
    )
    _stub(monkeypatch, [body])
    with pytest.raises(TreasurySeriesError) as caught:
        fetch_treasury_series("v2/accounting/od/debt_to_penny:missing_amt", cache_ttl_seconds=0)
    assert "no field named 'missing_amt'" in str(caught.value)
    assert "other_amt" in str(caught.value)


def test_an_endpoint_with_no_numeric_rows_raises(monkeypatch) -> None:
    body = json.dumps({"data": [], "meta": {"total-pages": 1, "labels": {}}})
    _stub(monkeypatch, [body])
    with pytest.raises(TreasurySeriesError) as caught:
        fetch_treasury_series("debt_to_penny", cache_ttl_seconds=0)
    assert "No numeric Treasury observations" in str(caught.value)


def test_an_id_with_no_field_is_refused_before_any_request(monkeypatch) -> None:
    seen = _stub(monkeypatch, [REAL_PAGE])
    with pytest.raises(ValueError) as caught:
        fetch_treasury_series("v2/accounting/od/debt_to_penny", cache_ttl_seconds=0)
    assert "endpoint:field" in str(caught.value)
    assert seen == []


def test_a_traversal_in_the_endpoint_is_refused(monkeypatch) -> None:
    """The endpoint lands in a URL PATH; ``../`` would retarget the request."""
    seen = _stub(monkeypatch, [REAL_PAGE])
    with pytest.raises(ValueError) as caught:
        fetch_treasury_series("v2/../../secret:amt", cache_ttl_seconds=0)
    assert "not a 'vN/path/to/endpoint' path" in str(caught.value)
    assert seen == []


# --------------------------------------------------------------------------
# caching and identity headers
# --------------------------------------------------------------------------

def test_a_cached_endpoint_is_served_without_a_second_request(monkeypatch) -> None:
    seen = _stub(monkeypatch, [REAL_PAGE])
    fetch_treasury_series("debt_to_penny", cache_ttl_seconds=600)
    fetch_treasury_series("debt_to_penny", cache_ttl_seconds=600)
    assert len(seen) == 1


def test_clearing_the_cache_forces_a_refetch(monkeypatch) -> None:
    seen = _stub(monkeypatch, [REAL_PAGE])
    fetch_treasury_series("debt_to_penny", cache_ttl_seconds=600)
    clear_treasury_cache()
    fetch_treasury_series("debt_to_penny", cache_ttl_seconds=600)
    assert len(seen) == 2


def test_the_fetcher_sends_identity_headers(monkeypatch) -> None:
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
    fetch_treasury_series("debt_to_penny", cache_ttl_seconds=0)
    assert captured["headers"]["User-agent"] == DEFAULT_USER_AGENT
