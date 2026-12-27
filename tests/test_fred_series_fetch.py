"""The one FRED fetch path: transport, limits, identity, cache (bd ReEquity-liz.11).

Entirely offline. Tests replace ``fred_series._read_url``, or the shared HTTP
client's session where the headers themselves are under test; a test that reached the network would also be a test
that sent traffic to a federal data source from CI.
"""

from __future__ import annotations

import json
from typing import Any

import pytest
from fake_http import FakeResponse, install_fake_session

from services.research.http_identity import DEFAULT_USER_AGENT
from services.research.series import EconomicSeries, FredSeriesError, FredSeriesMetadata, fred_series
from services.research.series import (
    clear_series_cache,
    fetch_fred_observation_rows,
    fetch_fred_series,
    fetch_fred_series_metadata,
)


CSV_BODY = """observation_date,CPIAUCSL
2025-07-01,320.0
2025-08-01,321.5
2025-09-01,.
2025-10-01,323.0
2025-11-01,324.25
2025-12-01,325.0
"""

METADATA_BODY = json.dumps(
    {
        "seriess": [
            {
                "id": "CPIAUCSL",
                "title": "Consumer Price Index for All Urban Consumers: All Items",
                "units": "Index 1982-1984=100",
                "seasonal_adjustment": "Seasonally Adjusted",
                "frequency_short": "M",
            }
        ]
    }
)


@pytest.fixture(autouse=True)
def _no_cache_between_tests(monkeypatch):
    monkeypatch.setattr(fred_series, "DEFAULT_CACHE_TTL_SECONDS", 0)
    clear_series_cache()
    yield
    clear_series_cache()


def _stub(monkeypatch, bodies: dict[str, str]) -> list[dict[str, Any]]:
    """Serve a body per URL substring and record every request."""
    seen: list[dict[str, Any]] = []

    def _fake_read(url: str, *, accept: str, timeout_seconds: float) -> str:
        seen.append({"url": url, "accept": accept, "timeout_seconds": timeout_seconds})
        for needle, body in bodies.items():
            if needle in url:
                return body
        raise AssertionError(f"unexpected URL: {url}")

    monkeypatch.setattr(fred_series, "_read_url", _fake_read)
    return seen


# --------------------------------------------------------------------------
# transport and the keyless path
# --------------------------------------------------------------------------

def test_a_keyless_install_still_gets_every_observation(monkeypatch) -> None:
    """The headline guarantee: no FRED_API_KEY, full data, empty metadata."""
    seen = _stub(monkeypatch, {"fredgraph.csv": CSV_BODY})
    series = fetch_fred_series("CPIAUCSL")

    assert isinstance(series, EconomicSeries)
    assert len(seen) == 1, "no key must mean no call to the credentialed API at all"
    assert "fredgraph.csv" in seen[0]["url"]
    assert "api.stlouisfed.org" not in seen[0]["url"]
    assert series.title == series.units == series.seasonal_adjustment == series.frequency == ""
    assert len(series.observations) == 5


def test_a_non_numeric_row_is_dropped_not_zeroed(monkeypatch) -> None:
    """FRED writes "." for a missing print. It is not the number zero."""
    _stub(monkeypatch, {"fredgraph.csv": CSV_BODY})
    series = fetch_fred_series("CPIAUCSL")
    assert "2025-09-01" not in series.dates
    assert 0.0 not in series.values


def test_observations_are_ascending_and_identify_their_source(monkeypatch) -> None:
    _stub(monkeypatch, {"fredgraph.csv": CSV_BODY})
    series = fetch_fred_series("CPIAUCSL")
    assert list(series.dates) == sorted(series.dates)
    assert series.first_observation is not None and series.first_observation.date == "2025-07-01"
    assert series.last_observation is not None and series.last_observation.value == 325.0
    assert series.source == "FRED"
    assert series.series_id == "CPIAUCSL"
    assert series.source_url == "https://fred.stlouisfed.org/series/CPIAUCSL"
    assert series.revision_basis == "revised-latest"


def test_a_descending_csv_is_sorted_rather_than_passed_through(monkeypatch) -> None:
    """The model would raise on descending rows, so the parser must sort.

    Not hypothetical: one of the three replaced fetchers asked FRED for
    descending data on purpose.
    """
    descending = "observation_date,CPIAUCSL\n2025-03-01,3\n2025-02-01,2\n2025-01-01,1\n"
    _stub(monkeypatch, {"fredgraph.csv": descending})
    series = fetch_fred_series("CPIAUCSL")
    assert series.dates == ("2025-01-01", "2025-02-01", "2025-03-01")
    assert series.values == (1.0, 2.0, 3.0)


def test_the_uppercase_value_column_fallback_is_honoured(monkeypatch) -> None:
    """One replaced fetcher read ``VALUE``, another read the series name."""
    body = "DATE,VALUE\n2025-01-01,5\n2025-02-01,6\n"
    _stub(monkeypatch, {"fredgraph.csv": body})
    assert fetch_fred_series("CPIAUCSL").values == (5.0, 6.0)


def test_no_numeric_observations_raises(monkeypatch) -> None:
    _stub(monkeypatch, {"fredgraph.csv": "observation_date,CPIAUCSL\n2025-01-01,.\n"})
    with pytest.raises(FredSeriesError) as caught:
        fetch_fred_series("CPIAUCSL")
    assert "No numeric FRED observations returned for CPIAUCSL" in str(caught.value)


def test_the_error_is_a_runtime_error_as_the_old_fetchers_raised(monkeypatch) -> None:
    """Call sites catch RuntimeError; subclassing keeps their handlers working."""
    assert issubclass(FredSeriesError, RuntimeError)


def test_an_empty_series_id_is_rejected_before_any_request(monkeypatch) -> None:
    seen = _stub(monkeypatch, {"fredgraph.csv": CSV_BODY})
    with pytest.raises(ValueError):
        fetch_fred_series("   ")
    assert seen == []


# --------------------------------------------------------------------------
# limit
# --------------------------------------------------------------------------

def test_limit_returns_the_LAST_n_observations_still_ascending(monkeypatch) -> None:
    """The gap_fill call site asked for 6 and got them newest-first. Not any more."""
    _stub(monkeypatch, {"fredgraph.csv": CSV_BODY})
    series = fetch_fred_series("CPIAUCSL", limit=3)
    assert series.dates == ("2025-10-01", "2025-11-01", "2025-12-01")
    assert series.values == (323.0, 324.25, 325.0)


def test_limit_none_is_the_full_history(monkeypatch) -> None:
    _stub(monkeypatch, {"fredgraph.csv": CSV_BODY})
    assert len(fetch_fred_series("CPIAUCSL", limit=None).observations) == 5


def test_a_limit_larger_than_the_history_is_the_whole_history(monkeypatch) -> None:
    _stub(monkeypatch, {"fredgraph.csv": CSV_BODY})
    assert len(fetch_fred_series("CPIAUCSL", limit=500).observations) == 5


def test_a_limit_below_one_is_rejected(monkeypatch) -> None:
    _stub(monkeypatch, {"fredgraph.csv": CSV_BODY})
    with pytest.raises(ValueError):
        fetch_fred_series("CPIAUCSL", limit=0)


# --------------------------------------------------------------------------
# metadata enrichment
# --------------------------------------------------------------------------

def test_a_key_enriches_metadata_without_changing_the_observations(monkeypatch) -> None:
    seen = _stub(monkeypatch, {"fredgraph.csv": CSV_BODY, "api.stlouisfed.org": METADATA_BODY})
    series = fetch_fred_series("CPIAUCSL", api_key="test-key-not-a-real-key")

    assert series.frequency == "M"
    assert series.units == "Index 1982-1984=100"
    assert series.seasonal_adjustment == "Seasonally Adjusted"
    assert series.title.startswith("Consumer Price Index")
    assert len(series.observations) == 5
    assert [entry["url"].split("?")[0] for entry in seen] == [
        "https://fred.stlouisfed.org/graph/fredgraph.csv",
        "https://api.stlouisfed.org/fred/series",
    ], "observations must come from the keyless CSV even when a key is present"


def test_a_rejected_key_degrades_to_empty_metadata_not_an_exception(monkeypatch) -> None:
    def _fake_read(url: str, *, accept: str, timeout_seconds: float) -> str:
        if "fredgraph.csv" in url:
            return CSV_BODY
        raise OSError("HTTP Error 400: Bad Request")

    monkeypatch.setattr(fred_series, "_read_url", _fake_read)
    series = fetch_fred_series("CPIAUCSL", api_key="rejected")
    assert series.frequency == ""
    assert len(series.observations) == 5, "a bad credential must not cost the data"


def test_a_frequency_this_layer_cannot_lag_becomes_empty(monkeypatch) -> None:
    """Semiannual has no entry in PERIODS_PER_YEAR, so yoy must not guess one."""
    body = json.dumps({"seriess": [{"frequency_short": "SA", "title": "T", "units": "U",
                                    "seasonal_adjustment": "NSA"}]})
    _stub(monkeypatch, {"fredgraph.csv": CSV_BODY, "api.stlouisfed.org": body})
    series = fetch_fred_series("CPIAUCSL", api_key="k")
    assert series.frequency == ""
    assert series.title == "T"


def test_metadata_alone_keeps_the_long_frequency_and_the_code(monkeypatch) -> None:
    body = json.dumps({"seriess": [{"id": "CPIAUCSL", "title": "  Consumer  Price Index ", "units": "U",
                                    "seasonal_adjustment": "SA", "frequency": "Monthly",
                                    "frequency_short": "m"}]})
    seen = _stub(monkeypatch, {"api.stlouisfed.org/fred/series?": body})

    metadata = fetch_fred_series_metadata("cpiaucsl", api_key="k", timeout_seconds=4)

    assert metadata == FredSeriesMetadata(
        series_id="CPIAUCSL",
        title="Consumer Price Index",
        units="U",
        seasonal_adjustment="SA",
        frequency="Monthly",
        frequency_short="M",
    )
    assert len(seen) == 1 and seen[0]["accept"] == "application/json"
    assert seen[0]["timeout_seconds"] == 4


@pytest.mark.parametrize(
    "body, message",
    [
        ("<html>down</html>", "FRED returned a body that is not JSON"),
        (json.dumps({"error_code": 400, "error_message": "Bad"}), "FRED API error 400: Bad"),
        (json.dumps({"seriess": []}), "No FRED metadata returned for CPIAUCSL."),
    ],
)
def test_metadata_alone_raises_where_the_series_degrades(monkeypatch, body, message) -> None:
    """One request, two contracts: raise for metadata alone, empty strings for a series."""
    _stub(monkeypatch, {"api.stlouisfed.org/fred/series?": body, "fredgraph.csv": CSV_BODY})

    with pytest.raises(FredSeriesError, match=message):
        fetch_fred_series_metadata("CPIAUCSL", api_key="k")
    series = fetch_fred_series("CPIAUCSL", api_key="k")
    assert (series.title, series.units, series.frequency) == ("", "", "")
    assert len(series.observations) == 5


def test_metadata_alone_needs_a_key_and_sends_nothing_without_one(monkeypatch) -> None:
    seen = _stub(monkeypatch, {})
    with pytest.raises(FredSeriesError, match="FRED_API_KEY is not configured"):
        fetch_fred_series_metadata("CPIAUCSL", api_key="  ")
    assert seen == []


# --------------------------------------------------------------------------
# identity headers
# --------------------------------------------------------------------------

def test_every_request_carries_the_project_user_agent(monkeypatch) -> None:
    """Assert what is actually sent.

    ``http_identity`` exists because ten hard-coded User-Agent literals once
    sent ``python-requests`` to federal APIs. This asserts the headers the
    series layer hands to the shared client's session, built at CALL time.
    """
    calls = install_fake_session(monkeypatch, lambda url: FakeResponse(CSV_BODY))
    fetch_fred_series("CPIAUCSL")

    assert len(calls) == 1
    assert calls[0]["headers"]["User-Agent"] == DEFAULT_USER_AGENT
    assert "text/csv" in calls[0]["headers"]["Accept"]
    assert calls[0]["timeout"] == fred_series.DEFAULT_TIMEOUT_SECONDS


def test_the_user_agent_env_override_takes_effect_after_import(monkeypatch) -> None:
    """Headers must be built in the call, not frozen at module import."""
    monkeypatch.setenv("REEQUITY_USER_AGENT", "ReEquity-test/9.9 (+https://example.invalid)")
    calls = install_fake_session(monkeypatch, lambda url: FakeResponse(CSV_BODY))
    fetch_fred_series("CPIAUCSL")
    assert calls[0]["headers"]["User-Agent"] == "ReEquity-test/9.9 (+https://example.invalid)"


# --------------------------------------------------------------------------
# cache
# --------------------------------------------------------------------------

def test_a_second_fetch_of_the_same_key_is_served_from_cache(monkeypatch) -> None:
    seen = _stub(monkeypatch, {"fredgraph.csv": CSV_BODY})
    first = fetch_fred_series("CPIAUCSL", cache_ttl_seconds=3600)
    second = fetch_fred_series("CPIAUCSL", cache_ttl_seconds=3600)
    assert len(seen) == 1, "the second call must not reach the transport"
    assert first.observations == second.observations


def test_the_cache_is_keyed_on_series_id_and_limit(monkeypatch) -> None:
    seen = _stub(monkeypatch, {"fredgraph.csv": CSV_BODY})
    fetch_fred_series("CPIAUCSL", cache_ttl_seconds=3600)
    fetch_fred_series("CPIAUCSL", limit=2, cache_ttl_seconds=3600)
    fetch_fred_series("UNRATE", cache_ttl_seconds=3600)
    assert len(seen) == 3


def test_a_zero_ttl_disables_the_cache(monkeypatch) -> None:
    seen = _stub(monkeypatch, {"fredgraph.csv": CSV_BODY})
    fetch_fred_series("CPIAUCSL", cache_ttl_seconds=0)
    fetch_fred_series("CPIAUCSL", cache_ttl_seconds=0)
    assert len(seen) == 2


def test_clear_series_cache_forces_a_refetch(monkeypatch) -> None:
    seen = _stub(monkeypatch, {"fredgraph.csv": CSV_BODY})
    fetch_fred_series("CPIAUCSL", cache_ttl_seconds=3600)
    clear_series_cache()
    fetch_fred_series("CPIAUCSL", cache_ttl_seconds=3600)
    assert len(seen) == 2


# --------------------------------------------------------------------------
# the row projection the CSV-writing call sites use
# --------------------------------------------------------------------------

def test_observation_rows_are_plain_ascending_dicts(monkeypatch) -> None:
    _stub(monkeypatch, {"fredgraph.csv": CSV_BODY})
    rows = fetch_fred_observation_rows("CPIAUCSL")
    assert rows[0] == {"date": "2025-07-01", "value": 320.0}
    assert [row["date"] for row in rows] == sorted(row["date"] for row in rows)
    assert set(rows[0]) == {"date", "value"}


def test_observation_rows_never_ask_for_metadata(monkeypatch) -> None:
    """The CSV-writing call sites must not pay for a second request."""
    seen = _stub(monkeypatch, {"fredgraph.csv": CSV_BODY})
    fetch_fred_observation_rows("CPIAUCSL")
    assert len(seen) == 1


# --------------------------------------------------------------------------
# observation window (bd ReEquity-ul2)
# --------------------------------------------------------------------------

def test_no_window_requests_the_same_url_as_before(monkeypatch) -> None:
    """Existing callers pass no window and must see no change on the wire."""
    seen = _stub(monkeypatch, {"fredgraph.csv": CSV_BODY})
    fetch_fred_series("CPIAUCSL")
    assert seen[0]["url"] == "https://fred.stlouisfed.org/graph/fredgraph.csv?id=CPIAUCSL"


def test_the_window_is_sent_as_cosd_and_coed(monkeypatch) -> None:
    seen = _stub(monkeypatch, {"fredgraph.csv": CSV_BODY})
    fetch_fred_series("CPIAUCSL", observation_start="2025-08-01", observation_end="2025-11-01")
    assert "cosd=2025-08-01" in seen[0]["url"]
    assert "coed=2025-11-01" in seen[0]["url"]


def test_the_window_is_enforced_even_if_fred_ignores_it(monkeypatch) -> None:
    """Inclusive on both ends, and applied before ``limit``."""
    _stub(monkeypatch, {"fredgraph.csv": CSV_BODY})
    series = fetch_fred_series("CPIAUCSL", observation_start="2025-08-01", observation_end="2025-11-01")
    assert series.dates == ("2025-08-01", "2025-10-01", "2025-11-01")
    limited = fetch_fred_observation_rows(
        "CPIAUCSL", limit=2, observation_start="2025-07-01", observation_end="2025-11-01"
    )
    assert [row["date"] for row in limited] == ["2025-10-01", "2025-11-01"]


def test_an_open_ended_window_is_allowed(monkeypatch) -> None:
    _stub(monkeypatch, {"fredgraph.csv": CSV_BODY})
    assert fetch_fred_series("CPIAUCSL", observation_start="2025-11-01").dates == ("2025-11-01", "2025-12-01")
    assert fetch_fred_series("CPIAUCSL", observation_end="2025-08-01").dates == ("2025-07-01", "2025-08-01")


def test_a_window_with_no_numeric_observations_raises(monkeypatch) -> None:
    _stub(monkeypatch, {"fredgraph.csv": CSV_BODY})
    with pytest.raises(FredSeriesError):
        fetch_fred_series("CPIAUCSL", observation_start="2026-01-01")


@pytest.mark.parametrize(
    "window",
    [
        {"observation_start": "2025/01/01"},
        {"observation_end": "yesterday"},
        {"observation_start": "2025-12-01", "observation_end": "2025-01-01"},
    ],
)
def test_a_malformed_or_inverted_window_is_rejected_before_any_request(monkeypatch, window) -> None:
    seen = _stub(monkeypatch, {"fredgraph.csv": CSV_BODY})
    with pytest.raises(ValueError):
        fetch_fred_series("CPIAUCSL", **window)
    assert seen == []


def test_the_cache_is_keyed_on_the_window(monkeypatch) -> None:
    seen = _stub(monkeypatch, {"fredgraph.csv": CSV_BODY})
    fetch_fred_series("CPIAUCSL", cache_ttl_seconds=3600)
    windowed = fetch_fred_series("CPIAUCSL", observation_start="2025-11-01", cache_ttl_seconds=3600)
    assert len(seen) == 2, "a windowed fetch must not be served the full-history entry"
    assert windowed.dates == ("2025-11-01", "2025-12-01")
