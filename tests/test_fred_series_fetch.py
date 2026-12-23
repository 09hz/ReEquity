"""The one FRED fetch path: transport, limits, identity, cache (bd ReEquity-liz.11).

Entirely offline. ``fred_series._read_url`` is the single HTTP seam and every
test here replaces it; a test that reached the network would also be a test
that sent traffic to a federal data source from CI.
"""

from __future__ import annotations

import json
from typing import Any

import pytest

from services.research.http_identity import DEFAULT_USER_AGENT
from services.research.series import EconomicSeries, FredSeriesError, fred_series
from services.research.series import clear_series_cache, fetch_fred_observation_rows, fetch_fred_series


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


# --------------------------------------------------------------------------
# identity headers
# --------------------------------------------------------------------------

def test_every_request_carries_the_project_user_agent(monkeypatch) -> None:
    """A bare urlopen on a string literal cannot carry a header. Assert the object.

    ``http_identity`` exists because ten hard-coded User-Agent literals once
    sent ``python-requests`` to federal APIs. This asserts the Request object
    the series layer hands to urlopen, built at CALL time.
    """
    captured: list[Any] = []

    class _Response:
        def read(self) -> bytes:
            return CSV_BODY.encode("utf-8")

        def __enter__(self):
            return self

        def __exit__(self, *exc) -> bool:
            return False

    def _fake_urlopen(request, timeout=None):
        captured.append(request)
        return _Response()

    monkeypatch.setattr(fred_series, "urlopen", _fake_urlopen)
    fetch_fred_series("CPIAUCSL")

    assert len(captured) == 1
    request = captured[0]
    assert not isinstance(request, str), "a string URL cannot carry a User-Agent"
    assert request.get_header("User-agent") == DEFAULT_USER_AGENT
    assert "text/csv" in request.get_header("Accept")


def test_the_user_agent_env_override_takes_effect_after_import(monkeypatch) -> None:
    """Headers must be built in the call, not frozen at module import."""
    captured: list[Any] = []

    class _Response:
        def read(self) -> bytes:
            return CSV_BODY.encode("utf-8")

        def __enter__(self):
            return self

        def __exit__(self, *exc) -> bool:
            return False

    monkeypatch.setenv("REEQUITY_USER_AGENT", "ReEquity-test/9.9 (+https://example.invalid)")
    monkeypatch.setattr(fred_series, "urlopen", lambda request, timeout=None: captured.append(request) or _Response())
    fetch_fred_series("CPIAUCSL")
    assert captured[0].get_header("User-agent") == "ReEquity-test/9.9 (+https://example.invalid)"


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
