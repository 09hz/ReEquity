"""The shared boundary helpers: one sort, one frequency reader, one cache.

bd ReEquity-liz.11 slice B. ``ordering`` and ``transport.SeriesCache`` exist
because by the second slice B fetcher there were already two copies of each,
which is the mechanism AGENTS.md rule 6 names. They are tested directly as well
as through the fetchers, because a helper every fetcher depends on deserves its
own failure message rather than five confusing ones.
"""

from __future__ import annotations

import pytest

from services.research.series import EconomicSeries, Observation, SeriesCache
from services.research.series.ordering import ascending, frequency_from_dates


def _observation(date: str, value: float) -> Observation:
    return Observation(date=date, value=value)


# --------------------------------------------------------------------------
# ascending
# --------------------------------------------------------------------------

def test_descending_input_comes_out_ascending() -> None:
    result = ascending([_observation("2025-03-01", 3.0), _observation("2025-01-01", 1.0)])
    assert [item.date for item in result] == ["2025-01-01", "2025-03-01"]


def test_a_duplicate_date_collapses_to_the_later_row() -> None:
    """Sources repeat a date when a figure is revised inside one response.

    The later row is the revision, which is what ``REVISED_LATEST`` means.
    """
    result = ascending(
        [
            _observation("2025-01-01", 1.0),
            _observation("2025-02-01", 2.0),
            _observation("2025-02-01", 2.5),
        ]
    )
    assert [(item.date, item.value) for item in result] == [
        ("2025-01-01", 1.0),
        ("2025-02-01", 2.5),
    ]


def test_the_result_satisfies_the_model_invariant() -> None:
    """The point of the helper: its output must be constructible.

    Shuffled, duplicated input that the model would reject outright goes in; a
    valid ``EconomicSeries`` comes out.
    """
    messy = [
        _observation("2025-03-01", 3.0),
        _observation("2025-01-01", 1.0),
        _observation("2025-03-01", 3.5),
        _observation("2025-02-01", 2.0),
    ]
    series = EconomicSeries(
        source="Probe",
        series_id="PROBE",
        title="",
        units="",
        seasonal_adjustment="",
        frequency="M",
        observations=ascending(messy),
        source_url="https://example.invalid/",
        retrieved_at="2026-12-22T00:00:00+00:00",
    )
    assert series.dates == ("2025-01-01", "2025-02-01", "2025-03-01")
    assert series.values == (1.0, 2.0, 3.5)


def test_an_empty_input_is_an_empty_tuple_not_an_error() -> None:
    assert ascending([]) == ()


# --------------------------------------------------------------------------
# frequency_from_dates
# --------------------------------------------------------------------------

@pytest.mark.parametrize(
    "dates,expected",
    [
        (["2025-01-01", "2025-02-01", "2025-03-01"], "M"),
        (["2025-01-01", "2025-04-01", "2025-07-01"], "Q"),
        (["2023-01-01", "2024-01-01", "2025-01-01"], "A"),
        (["2025-01-01", "2025-01-02", "2025-01-03"], "D"),
        (["2025-01-06", "2025-01-13", "2025-01-20"], "W"),
    ],
)
def test_clean_spacing_reads_as_its_frequency(dates: list[str], expected: str) -> None:
    assert frequency_from_dates(dates) == expected


def test_business_daily_spacing_reads_as_daily() -> None:
    """Fri-to-Mon is a three-day gap; Treasury's daily series looks like this."""
    assert frequency_from_dates(["2026-12-17", "2026-12-18", "2026-12-21"]) == "D"


def test_semiannual_spacing_reads_as_unknown_not_as_a_neighbour() -> None:
    """Six-month spacing has no honest answer in (D, W, M, Q, A).

    "" is what makes ``transforms.yoy`` raise rather than compare the wrong two
    observations with a borrowed lag.
    """
    assert frequency_from_dates(["2024-01-01", "2024-07-01", "2025-01-01"]) == ""


def test_ragged_spacing_reads_as_unknown() -> None:
    assert frequency_from_dates(["2025-01-01", "2025-02-01", "2025-06-01"]) == ""


def test_a_single_observation_has_no_inferable_frequency() -> None:
    assert frequency_from_dates(["2025-01-01"]) == ""
    assert frequency_from_dates([]) == ""


def test_an_unparseable_date_reads_as_unknown_rather_than_raising() -> None:
    """A fetcher's job is to hand the model something valid; the model judges."""
    assert frequency_from_dates(["2025-01-01", "not-a-date"]) == ""


def test_every_inferred_frequency_is_one_the_model_accepts() -> None:
    """A frequency outside FREQUENCIES would make EconomicSeries unbuildable."""
    from services.research.series import FREQUENCIES

    samples = [
        ["2025-01-01", "2025-01-02"],
        ["2025-01-06", "2025-01-13"],
        ["2025-01-01", "2025-02-01"],
        ["2025-01-01", "2025-04-01"],
        ["2024-01-01", "2025-01-01"],
        ["2024-01-01", "2024-07-01"],
    ]
    for dates in samples:
        assert frequency_from_dates(dates) in (*FREQUENCIES, ""), dates


# --------------------------------------------------------------------------
# SeriesCache
# --------------------------------------------------------------------------

def test_a_stored_value_is_returned_within_its_ttl() -> None:
    cache: SeriesCache[str, int] = SeriesCache()
    cache.put("key", 1, ttl_seconds=600)
    assert cache.get("key", ttl_seconds=600) == 1


def test_a_zero_ttl_lookup_bypasses_the_cache_entirely() -> None:
    """How every test and an explicit refresh avoids it, without a second path."""
    cache: SeriesCache[str, int] = SeriesCache()
    cache.put("key", 1, ttl_seconds=600)
    assert cache.get("key", ttl_seconds=0) is None


def test_a_zero_ttl_store_keeps_nothing() -> None:
    cache: SeriesCache[str, int] = SeriesCache()
    cache.put("key", 1, ttl_seconds=0)
    assert len(cache) == 0


def test_an_expired_entry_is_not_served(monkeypatch) -> None:
    """Time is injected rather than slept through."""
    from services.research.series import transport

    clock = {"now": 1000.0}
    monkeypatch.setattr(transport.time, "monotonic", lambda: clock["now"])
    cache: SeriesCache[str, int] = SeriesCache()
    cache.put("key", 1, ttl_seconds=60)
    clock["now"] = 1059.0
    assert cache.get("key", ttl_seconds=60) == 1
    clock["now"] = 1061.0
    assert cache.get("key", ttl_seconds=60) is None


def test_the_cache_is_bounded_and_evicts_the_oldest() -> None:
    cache: SeriesCache[int, int] = SeriesCache(max_entries=3)
    for n in range(5):
        cache.put(n, n, ttl_seconds=600)
    assert len(cache) == 3
    assert cache.get(0, ttl_seconds=600) is None
    assert cache.get(4, ttl_seconds=600) == 4


def test_clearing_empties_it() -> None:
    cache: SeriesCache[str, int] = SeriesCache()
    cache.put("key", 1, ttl_seconds=600)
    cache.clear()
    assert len(cache) == 0
    assert cache.get("key", ttl_seconds=600) is None


def test_each_source_holds_its_own_instance() -> None:
    """Keyed per source BY CONSTRUCTION: a BLS entry cannot be served to FRED.

    Same key, different caches -- which is why the key does not need a source
    prefix and cannot be given the wrong one.
    """
    from services.research.series import bls_series, fred_series, treasury_series, worldbank_series

    caches = [
        fred_series._CACHE,
        bls_series._CACHE,
        treasury_series._CACHE,
        worldbank_series._CACHE,
    ]
    assert len({id(cache) for cache in caches}) == len(caches)


def test_clearing_all_caches_clears_every_one() -> None:
    """One call rather than five, so a refresh cannot half-happen."""
    from services.research.series import clear_all_series_caches
    from services.research.series import bea_series, bls_series, fred_series, treasury_series, worldbank_series

    caches = [
        fred_series._CACHE,
        bls_series._CACHE,
        treasury_series._CACHE,
        worldbank_series._CACHE,
        bea_series._CACHE,
    ]
    for index, cache in enumerate(caches):
        cache.put(f"probe-{index}", "value", ttl_seconds=600)
    assert all(len(cache) for cache in caches)

    clear_all_series_caches()
    assert not any(len(cache) for cache in caches)
