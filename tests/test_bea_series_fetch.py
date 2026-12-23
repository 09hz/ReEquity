"""BEA needs a key, and says so clearly (bd ReEquity-liz.11 slice B).

Entirely offline -- ``transport.read_url`` is the single HTTP seam.

PROVENANCE. ``REAL_NO_KEY`` is a REAL response, captured verbatim from
``apps.bea.gov/api/data`` with an empty ``UserID`` on 2026-12-22, so the
``BEAAPI.Results.Error.APIErrorDescription`` nesting is observed. Everything
describing a SUCCESSFUL BEA response is hand-written from the published API
shape: no key was available to this lane, so a real data payload was never
seen. That is this module's honest gap -- if a key turns up, re-check
``_parse_rows`` and ``_metadata`` against a live table before trusting them.
"""

from __future__ import annotations

import json
from typing import Any

import pytest

from services.research.series import (
    BeaSeriesError,
    EconomicSeries,
    clear_bea_cache,
    fetch_bea_series,
)
from services.research.series import bea_series

#: Captured live with no key. 200 OK, error nested two levels down.
REAL_NO_KEY = json.dumps(
    {
        "BEAAPI": {
            "Request": {"RequestParam": [{"ParameterName": "USERID", "ParameterValue": ""}]},
            "Results": {
                "Error": {
                    "APIErrorCode": "1",
                    "APIErrorDescription": "Invalid Request - Invalid API UserId.",
                }
            },
        }
    }
)

SUCCESS = json.dumps(
    {
        "BEAAPI": {
            "Results": {
                "Statistic": "NIPA Table",
                "UTCProductionTime": "2026-12-22T00:00:00",
                "Notes": [{"NoteRef": "T10101", "NoteText": "Table 1.1.1. Percent Change in Real GDP"}],
                "Data": [
                    {
                        "TableName": "T10101",
                        "LineNumber": "1",
                        "LineDescription": "Gross domestic product",
                        "TimePeriod": "2025Q3",
                        "CL_UNIT": "Percent",
                        "UNIT_MULT": "0",
                        "DataValue": "2.8",
                    },
                    {
                        "TableName": "T10101",
                        "LineNumber": "1",
                        "LineDescription": "Gross domestic product",
                        "TimePeriod": "2025Q1",
                        "CL_UNIT": "Percent",
                        "UNIT_MULT": "0",
                        "DataValue": "1.6",
                    },
                    {
                        "TableName": "T10101",
                        "LineNumber": "1",
                        "LineDescription": "Gross domestic product",
                        "TimePeriod": "2025Q2",
                        "CL_UNIT": "Percent",
                        "UNIT_MULT": "0",
                        "DataValue": "3.0",
                    },
                ],
            }
        }
    }
)


@pytest.fixture(autouse=True)
def _no_cache_or_ambient_key(monkeypatch):
    """No ambient ``BEA_API_KEY`` may leak into a test from the environment."""
    monkeypatch.delenv(bea_series.API_KEY_ENV_VAR, raising=False)
    clear_bea_cache()
    yield
    clear_bea_cache()


def _stub(monkeypatch, body: str) -> list[str]:
    seen: list[str] = []

    def _fake_read(url, *, accept, timeout_seconds=12.0, data=None, content_type=""):
        seen.append(url)
        return body

    monkeypatch.setattr(bea_series, "read_url", _fake_read)
    return seen


# --------------------------------------------------------------------------
# the no-key path: a clear refusal, never an empty series, never a crash
# --------------------------------------------------------------------------

def test_no_key_raises_before_any_request_is_sent(monkeypatch) -> None:
    """Not even a wasted call to a federal API to be told what we know."""
    seen = _stub(monkeypatch, REAL_NO_KEY)
    with pytest.raises(BeaSeriesError) as caught:
        fetch_bea_series("NIPA/T10101/1", cache_ttl_seconds=0)
    assert seen == [], "a keyless BEA call must not reach the network at all"
    message = str(caught.value)
    assert "BEA_API_KEY" in message
    assert "NIPA/T10101/1" in message


def test_the_no_key_error_is_catchable_as_a_runtime_error(monkeypatch) -> None:
    """A caller already wrapping FRED in ``except RuntimeError`` keeps working."""
    _stub(monkeypatch, REAL_NO_KEY)
    with pytest.raises(RuntimeError):
        fetch_bea_series("NIPA/T10101/1", cache_ttl_seconds=0)


def test_no_key_never_returns_an_empty_series(monkeypatch) -> None:
    """An empty series charts as a blank panel reading "BEA has no data"."""
    _stub(monkeypatch, REAL_NO_KEY)
    try:
        result = fetch_bea_series("NIPA/T10101/1", cache_ttl_seconds=0)
    except BeaSeriesError:
        return
    raise AssertionError(f"expected BeaSeriesError, got a series: {result!r}")


def test_a_key_in_the_environment_is_read_at_call_time(monkeypatch) -> None:
    """Set after import and it must still take effect -- see http_identity."""
    seen = _stub(monkeypatch, SUCCESS)
    monkeypatch.setenv(bea_series.API_KEY_ENV_VAR, "env-key")
    fetch_bea_series("NIPA/T10101/1", cache_ttl_seconds=0)
    assert "UserID=env-key" in seen[0]


def test_an_explicit_key_wins_over_the_environment(monkeypatch) -> None:
    seen = _stub(monkeypatch, SUCCESS)
    monkeypatch.setenv(bea_series.API_KEY_ENV_VAR, "env-key")
    fetch_bea_series("NIPA/T10101/1", api_key="explicit-key", cache_ttl_seconds=0)
    assert "UserID=explicit-key" in seen[0]


def test_a_rejected_key_surfaces_beas_own_description(monkeypatch) -> None:
    """Against the REAL captured error body, with a (bad) key present."""
    _stub(monkeypatch, REAL_NO_KEY)
    with pytest.raises(BeaSeriesError) as caught:
        fetch_bea_series("NIPA/T10101/1", api_key="bad-key", cache_ttl_seconds=0)
    assert "Invalid API UserId" in str(caught.value)


# --------------------------------------------------------------------------
# the ascending-order boundary and periods
# --------------------------------------------------------------------------

def test_out_of_order_rows_come_back_ascending(monkeypatch) -> None:
    """The fixture deliberately lists Q3, Q1, Q2 -- BEA does not promise order."""
    _stub(monkeypatch, SUCCESS)
    series = fetch_bea_series("NIPA/T10101/1", api_key="key", cache_ttl_seconds=0)

    assert isinstance(series, EconomicSeries)
    assert series.dates == ("2025-01-01", "2025-04-01", "2025-07-01")
    assert series.values == (1.6, 3.0, 2.8)


def test_a_quarter_becomes_the_first_day_of_that_quarter(monkeypatch) -> None:
    _stub(monkeypatch, SUCCESS)
    series = fetch_bea_series("NIPA/T10101/1", api_key="key", cache_ttl_seconds=0)
    assert series.dates[-1] == "2025-07-01"
    assert series.frequency == "Q"


def test_an_annual_request_reports_an_annual_frequency(monkeypatch) -> None:
    body = json.dumps(
        {
            "BEAAPI": {
                "Results": {
                    "Data": [
                        {"LineNumber": "1", "TimePeriod": "2024", "DataValue": "2.9", "CL_UNIT": "Percent"},
                        {"LineNumber": "1", "TimePeriod": "2023", "DataValue": "2.5", "CL_UNIT": "Percent"},
                    ]
                }
            }
        }
    )
    _stub(monkeypatch, body)
    series = fetch_bea_series("NIPA/T10101/1", frequency="A", api_key="key", cache_ttl_seconds=0)
    assert series.dates == ("2023-01-01", "2024-01-01")
    assert series.frequency == "A"


def test_a_suppressed_value_is_skipped_rather_than_charted(monkeypatch) -> None:
    """BEA writes ``(D)`` for a figure withheld to avoid disclosure."""
    body = json.dumps(
        {
            "BEAAPI": {
                "Results": {
                    "Data": [
                        {"LineNumber": "1", "TimePeriod": "2025Q1", "DataValue": "(D)"},
                        {"LineNumber": "1", "TimePeriod": "2025Q2", "DataValue": "3.0"},
                        {"LineNumber": "1", "TimePeriod": "2025Q3", "DataValue": "2.8"},
                    ]
                }
            }
        }
    )
    _stub(monkeypatch, body)
    series = fetch_bea_series("NIPA/T10101/1", api_key="key", cache_ttl_seconds=0)
    assert series.dates == ("2025-04-01", "2025-07-01")


def test_a_thousands_separator_in_a_value_is_parsed(monkeypatch) -> None:
    body = json.dumps(
        {
            "BEAAPI": {
                "Results": {
                    "Data": [
                        {"LineNumber": "1", "TimePeriod": "2025Q1", "DataValue": "27,967.7"},
                        {"LineNumber": "1", "TimePeriod": "2025Q2", "DataValue": "28,142.1"},
                    ]
                }
            }
        }
    )
    _stub(monkeypatch, body)
    series = fetch_bea_series("NIPA/T10101/1", api_key="key", cache_ttl_seconds=0)
    assert series.values == (27967.7, 28142.1)


def test_rows_from_another_line_are_filtered_out(monkeypatch) -> None:
    """A response that quietly widened to the whole table must not merge."""
    body = json.dumps(
        {
            "BEAAPI": {
                "Results": {
                    "Data": [
                        {"LineNumber": "1", "TimePeriod": "2025Q1", "DataValue": "1.6"},
                        {"LineNumber": "2", "TimePeriod": "2025Q1", "DataValue": "99.9"},
                        {"LineNumber": "1", "TimePeriod": "2025Q2", "DataValue": "3.0"},
                    ]
                }
            }
        }
    )
    _stub(monkeypatch, body)
    series = fetch_bea_series("NIPA/T10101/1", api_key="key", cache_ttl_seconds=0)
    assert series.values == (1.6, 3.0)
    assert 99.9 not in series.values


# --------------------------------------------------------------------------
# metadata and identity
# --------------------------------------------------------------------------

def test_the_line_description_becomes_the_title(monkeypatch) -> None:
    _stub(monkeypatch, SUCCESS)
    series = fetch_bea_series("NIPA/T10101/1", api_key="key", cache_ttl_seconds=0)
    assert series.title == "Gross domestic product"
    assert series.units == "Percent"
    assert series.series_id == "NIPA/T10101/1"
    assert series.source == "BEA"


def test_a_unit_multiplier_is_reported_not_applied(monkeypatch) -> None:
    """Applying it would make these numbers disagree with BEA's own table."""
    body = json.dumps(
        {
            "BEAAPI": {
                "Results": {
                    "Data": [
                        {"LineNumber": "1", "TimePeriod": "2025Q1", "DataValue": "100", "CL_UNIT": "Dollars", "UNIT_MULT": "6"},
                        {"LineNumber": "1", "TimePeriod": "2025Q2", "DataValue": "200", "CL_UNIT": "Dollars", "UNIT_MULT": "6"},
                    ]
                }
            }
        }
    )
    _stub(monkeypatch, body)
    series = fetch_bea_series("NIPA/T10101/1", api_key="key", cache_ttl_seconds=0)
    assert series.values == (100.0, 200.0)
    assert series.units == "Dollars (x10^6)"


# --------------------------------------------------------------------------
# validation and failure
# --------------------------------------------------------------------------

def test_an_id_that_is_not_dataset_table_line_is_refused(monkeypatch) -> None:
    seen = _stub(monkeypatch, SUCCESS)
    with pytest.raises(ValueError) as caught:
        fetch_bea_series("NIPA/T10101", api_key="key", cache_ttl_seconds=0)
    assert "DATASET/TABLE/LINE" in str(caught.value)
    assert seen == []


def test_an_unmappable_frequency_is_refused_rather_than_guessed(monkeypatch) -> None:
    seen = _stub(monkeypatch, SUCCESS)
    with pytest.raises(ValueError) as caught:
        fetch_bea_series("NIPA/T10101/1", frequency="W", api_key="key", cache_ttl_seconds=0)
    assert "not one of" in str(caught.value)
    assert seen == []


def test_an_empty_table_raises_rather_than_returning_an_empty_series(monkeypatch) -> None:
    body = json.dumps({"BEAAPI": {"Results": {"Data": []}}})
    _stub(monkeypatch, body)
    with pytest.raises(BeaSeriesError) as caught:
        fetch_bea_series("NIPA/T10101/1", api_key="key", cache_ttl_seconds=0)
    assert "No numeric BEA observations" in str(caught.value)


def test_a_body_that_is_not_json_names_the_source(monkeypatch) -> None:
    _stub(monkeypatch, "<html>maintenance</html>")
    with pytest.raises(BeaSeriesError) as caught:
        fetch_bea_series("NIPA/T10101/1", api_key="key", cache_ttl_seconds=0)
    assert "BEA returned a body that is not JSON" in str(caught.value)


# --------------------------------------------------------------------------
# caching
# --------------------------------------------------------------------------

def test_a_cached_table_is_served_without_a_second_request(monkeypatch) -> None:
    seen = _stub(monkeypatch, SUCCESS)
    fetch_bea_series("NIPA/T10101/1", api_key="key", cache_ttl_seconds=600)
    fetch_bea_series("NIPA/T10101/1", api_key="key", cache_ttl_seconds=600)
    assert len(seen) == 1


def test_the_api_key_is_not_part_of_the_cache_key(monkeypatch) -> None:
    """A credential is not part of a series' identity, and tracebacks print keys."""
    seen = _stub(monkeypatch, SUCCESS)
    fetch_bea_series("NIPA/T10101/1", api_key="first-key", cache_ttl_seconds=600)
    fetch_bea_series("NIPA/T10101/1", api_key="second-key", cache_ttl_seconds=600)
    assert len(seen) == 1


def test_two_frequencies_of_one_line_do_not_share_a_cache_entry(monkeypatch) -> None:
    seen = _stub(monkeypatch, SUCCESS)
    fetch_bea_series("NIPA/T10101/1", frequency="Q", api_key="key", cache_ttl_seconds=600)
    fetch_bea_series("NIPA/T10101/1", frequency="A", api_key="key", cache_ttl_seconds=600)
    assert len(seen) == 2
