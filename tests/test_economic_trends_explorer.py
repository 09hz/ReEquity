"""The Economic Trends screen really goes through transforms and alignment.

bd ReEquity-liz.12.1. Every fetch is injected; nothing here touches a network.
"""

from __future__ import annotations

import pytest

from services.research.series import EconomicSeries, Observation
from services.research.trends.callbacks import render_trend
from services.research.trends.explorer import TrendRequest, load_trend
from services.research.trends.registry import KNOWN_SERIES, chartable_sources, choices_for


def _series(series_id, dates, frequency):
    return EconomicSeries(
        source="FRED", series_id=series_id, title="", units="Index", seasonal_adjustment="",
        frequency=frequency,
        observations=tuple(Observation(date, 100.0 + n) for n, date in enumerate(dates)),
        source_url="https://example.invalid", retrieved_at="2026-01-02T03:04:05+00:00",
    )


MONTHS = [f"2024-{m:02d}-01" for m in range(1, 13)]
QUARTERS = ["2024-01-01", "2024-04-01", "2024-07-01", "2024-10-01"]


def _fake(descriptor, series_id):
    if series_id == "GDPC1":
        return _series(series_id, QUARTERS, "Q")
    return _series(series_id, MONTHS, "M")


def test_every_curated_series_belongs_to_a_chartable_source():
    keys = {source.key for source in chartable_sources()}
    assert "imf" not in keys
    assert {choice.source_key for choice in KNOWN_SERIES} == keys
    assert all(choices_for(key) for key in keys)


def test_mixed_frequencies_are_downsampled_and_the_user_is_told():
    result = load_trend(TrendRequest((("fred", "CPIAUCSL"), ("fred", "GDPC1"))), fetch=_fake)
    assert result.frequency == "Q"
    assert [len(item.observations) for item in result.series] == [4, 4]
    assert any("CPIAUCSL" in note and "quarterly" in note for note in result.notes)
    assert not any("GDPC1" in note for note in result.notes)


def test_a_source_without_series_and_a_raising_fetch_become_errors():
    def fetch(descriptor, series_id):
        raise RuntimeError("unparsed response")

    result = load_trend(
        TrendRequest((("imf", "X"), ("nope", "Y"), ("bea", "NIPA/T10101/1"))), fetch=fetch
    )
    assert result.series == () and result.frequency == ""
    imf, unknown, bea = result.errors
    assert "IMF" in imf and "no series fetcher" in imf
    assert "nope" in unknown
    assert "NIPA/T10101/1" in bea and "unparsed response" in bea


def test_an_unknown_transform_is_an_error():
    result = load_trend(TrendRequest((("fred", "UNRATE"),), transform="magic"), fetch=_fake)
    assert result.series == () and "magic" in result.errors[0]


@pytest.mark.parametrize("transform, expected", [("rolling_mean", 8), ("change", 11), ("level", 12)])
def test_the_transform_is_applied(transform, expected):
    request = TrendRequest((("fred", "UNRATE"),), transform=transform, window=5)
    result = load_trend(request, fetch=_fake)
    assert len(result.series[0].observations) == expected


def test_fred_without_a_key_states_no_frequency_and_still_aligns():
    def fetch(descriptor, series_id):
        dates = QUARTERS if series_id == "GDPC1" else MONTHS
        return _series(series_id, dates, "")

    result = load_trend(TrendRequest((("fred", "CPIAUCSL"), ("fred", "GDPC1"))), fetch=fetch)
    assert not result.errors and result.frequency == "Q"
    assert any("stated no frequency" in note for note in result.notes)


def test_a_missing_month_is_disclosed_for_lagged_transforms():
    def fetch(descriptor, series_id):
        return _series(series_id, [d for d in MONTHS if d != "2024-06-01"], "")

    result = load_trend(TrendRequest((("bls", "CUSR0000SA0"),), transform="change"), fetch=fetch)
    assert any("missing periods" in note for note in result.notes)


def test_the_screen_labels_each_series_and_shows_errors():
    figure, listed, notes, errors = render_trend(["fred|UNRATE", "imf|X"], "level", 3, fetch=_fake)
    assert "revised-latest, fetched 2026-01-02T03:04:05+00:00" in figure.data[0].name
    assert len(listed) == 1 and len(errors) == 1
