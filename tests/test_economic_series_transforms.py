"""Series transforms are honest at the edges (bd ReEquity-liz.11).

A lag-N transform drops its first N points. Every test here asserts the output
LENGTH as well as the values, because the failure these transforms exist to
prevent is a leading padded point that charts identically to data -- the three
replaced FRED call sites each computed "change vs prior" inline and a reader
could not tell padding from a release.

``yoy`` picks its lag from the series FREQUENCY. A fixed 12 is right for
monthly and wrong for everything else, so quarterly and annual are tested
against monthly on the SAME values.
"""

from __future__ import annotations

import pytest

from services.research.series import (
    EconomicSeries,
    Observation,
    change,
    index_to_100,
    level,
    pct_change,
    rolling_mean,
    yoy,
)


def _monthly(count: int, start_year: int = 2024) -> list[str]:
    dates: list[str] = []
    year, month = start_year, 1
    for _ in range(count):
        dates.append(f"{year:04d}-{month:02d}-01")
        month += 1
        if month > 12:
            month, year = 1, year + 1
    return dates


def _series(values: list[float], *, frequency: str = "M", dates: list[str] | None = None) -> EconomicSeries:
    if dates is None:
        if frequency == "M":
            dates = _monthly(len(values))
        elif frequency == "Q":
            dates = [f"{2024 + i // 4:04d}-{1 + 3 * (i % 4):02d}-01" for i in range(len(values))]
        elif frequency == "A":
            dates = [f"{2010 + i:04d}-01-01" for i in range(len(values))]
        else:
            raise AssertionError("pass dates for this frequency")
    return EconomicSeries(
        source="FRED",
        series_id="TESTSERIES",
        title="Test series",
        units="Index",
        seasonal_adjustment="Seasonally Adjusted",
        frequency=frequency,
        observations=tuple(Observation(date, float(value)) for date, value in zip(dates, values)),
        source_url="https://fred.stlouisfed.org/series/TESTSERIES",
        retrieved_at="2026-12-22T00:00:00+00:00",
    )


def test_level_is_the_identity() -> None:
    series = _series([1.0, 2.0, 3.0])
    assert level(series) is series


def test_change_drops_the_first_point_and_is_not_zero_filled() -> None:
    series = _series([10.0, 12.0, 11.0, 15.0])
    result = change(series)
    assert len(result.observations) == 3, "a lag-1 change must be one point shorter than its input"
    assert result.dates == ("2024-02-01", "2024-03-01", "2024-04-01")
    assert result.values == (2.0, -1.0, 4.0)
    assert result.dates[0] != series.dates[0], "the first input date must not appear in a lag-1 output"


def test_change_over_three_periods_drops_three_points() -> None:
    series = _series([1.0, 2.0, 3.0, 4.0, 5.0, 6.0])
    result = change(series, periods=3)
    assert len(result.observations) == 3
    assert result.values == (3.0, 3.0, 3.0)
    assert result.dates == ("2024-04-01", "2024-05-01", "2024-06-01")


def test_pct_change_is_in_percent_and_relabels_its_units() -> None:
    series = _series([100.0, 110.0, 99.0])
    result = pct_change(series)
    assert len(result.observations) == 2
    assert result.values == pytest.approx((10.0, -10.0))
    assert result.units == "Percent change", "a percent change of an index is not an index"


def test_pct_change_drops_a_point_whose_base_is_zero() -> None:
    """An undefined percentage is not a data point, and must not be infinity."""
    series = _series([0.0, 5.0, 10.0])
    result = pct_change(series)
    assert len(result.observations) == 1
    assert result.dates == ("2024-03-01",)
    assert result.values == pytest.approx((100.0,))


def test_yoy_on_a_monthly_series_lags_twelve() -> None:
    values = [100.0 + index for index in range(25)]
    result = yoy(_series(values, frequency="M"))
    assert len(result.observations) == 13, "25 monthly points minus a 12-month lag is 13"
    assert result.dates[0] == "2025-01-01"
    assert result.values[0] == pytest.approx(12.0 / 100.0 * 100.0)
    assert result.units == "Percent change from year ago"


def test_yoy_on_a_quarterly_series_lags_four_not_twelve() -> None:
    """The same values at quarterly frequency must give a DIFFERENT answer.

    This is the assertion that a hard-coded 12 cannot satisfy: with 25 points a
    lag of 12 leaves 13 and a lag of 4 leaves 21, and the first value differs.
    """
    values = [100.0 + index for index in range(25)]
    result = yoy(_series(values, frequency="Q"))
    assert len(result.observations) == 21, "25 quarterly points minus a 4-quarter lag is 21"
    assert result.values[0] == pytest.approx(4.0 / 100.0 * 100.0)


def test_yoy_on_an_annual_series_lags_one() -> None:
    values = [100.0, 102.0, 105.0]
    result = yoy(_series(values, frequency="A"))
    assert len(result.observations) == 2
    assert result.values == pytest.approx((2.0, 3.0 / 102.0 * 100.0))


def test_yoy_on_a_daily_series_matches_by_calendar_date() -> None:
    """Daily gaps vary with weekends, so no integer lag is right for them."""
    dates = ["2024-01-01", "2024-06-03", "2025-01-02", "2025-06-10"]
    series = _series([100.0, 110.0, 120.0, 130.0], frequency="D", dates=dates)
    result = yoy(series)
    assert result.dates == ("2025-01-02", "2025-06-10")
    # 2025-01-02's match is the latest observation on or before 2024-01-02.
    assert result.values[0] == pytest.approx(20.0)
    # 2025-06-10's match is the latest on or before 2024-06-10, i.e. 2024-06-03.
    assert result.values[1] == pytest.approx((130.0 - 110.0) / 110.0 * 100.0)


def test_yoy_refuses_a_series_with_an_unknown_frequency() -> None:
    series = _series([1.0, 2.0, 3.0], frequency="M")
    unknown = series.with_observations(series.observations, frequency="")
    with pytest.raises(ValueError) as caught:
        yoy(unknown)
    assert "needs a frequency to pick its lag" in str(caught.value)


def test_yoy_of_a_series_shorter_than_its_lag_is_empty_not_padded() -> None:
    result = yoy(_series([1.0, 2.0, 3.0], frequency="M"))
    assert result.observations == ()


def test_rolling_mean_drops_the_partial_windows() -> None:
    series = _series([1.0, 2.0, 3.0, 4.0, 5.0])
    result = rolling_mean(series, 3)
    assert len(result.observations) == 3, "a 3-point window over 5 points yields 3 means"
    assert result.dates == ("2024-03-01", "2024-04-01", "2024-05-01")
    assert result.values == pytest.approx((2.0, 3.0, 4.0))
    assert result.units == "Index, 3-period mean"


def test_rolling_mean_window_of_one_is_the_identity_in_values() -> None:
    series = _series([1.0, 2.0, 3.0])
    assert rolling_mean(series, 1).values == (1.0, 2.0, 3.0)


def test_index_to_100_defaults_to_the_first_observation() -> None:
    series = _series([50.0, 55.0, 60.0])
    result = index_to_100(series)
    assert len(result.observations) == 3, "rescaling drops nothing"
    assert result.values == pytest.approx((100.0, 110.0, 120.0))
    assert result.units == "Index (2024-01-01 = 100)"


def test_index_to_100_honours_an_explicit_base_date() -> None:
    series = _series([50.0, 55.0, 60.0])
    result = index_to_100(series, base_date="2024-02-01")
    assert result.values == pytest.approx((50.0 / 55.0 * 100.0, 100.0, 60.0 / 55.0 * 100.0))
    assert result.units == "Index (2024-02-01 = 100)"


def test_index_to_100_refuses_a_base_date_the_series_does_not_have() -> None:
    """Silently picking a neighbour would mislabel the chart's own axis."""
    with pytest.raises(ValueError) as caught:
        index_to_100(_series([50.0, 55.0]), base_date="2023-07-01")
    assert "is not an observation in this series" in str(caught.value)


def test_index_to_100_refuses_a_zero_base() -> None:
    with pytest.raises(ValueError) as caught:
        index_to_100(_series([0.0, 5.0]))
    assert "whose value is 0" in str(caught.value)


def test_transforms_compose_and_keep_the_ascending_invariant() -> None:
    values = [100.0 + index * 1.5 for index in range(30)]
    result = yoy(rolling_mean(_series(values, frequency="M"), 3))
    assert len(result.observations) == 30 - 2 - 12
    assert list(result.dates) == sorted(result.dates)


def test_a_non_positive_window_is_rejected() -> None:
    with pytest.raises(ValueError):
        rolling_mean(_series([1.0, 2.0]), 0)
    with pytest.raises(ValueError):
        change(_series([1.0, 2.0]), periods=0)
