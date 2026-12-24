"""Aligning series of different frequencies never invents a point (bd ReEquity-liz.11).

The product requirement is charting monthly CPI against quarterly GDP. Two
things can produce that picture and only one of them is data:

* downsample the monthly series to quarter-ends -- every point is a figure FRED
  actually published, and
* upsample the quarterly series to months -- two points in three are invented.

``align`` does the first and REFUSES the second. These tests pin the refusal,
because a forward-filled point charts identically to a release and a reader
comparing the lines would be reading fiction as evidence.
"""

from __future__ import annotations

import pytest

from services.research.series import EconomicSeries, Observation, align, align_to_coarsest


def _series(series_id: str, frequency: str, pairs: list[tuple[str, float]]) -> EconomicSeries:
    return EconomicSeries(
        source="FRED",
        series_id=series_id,
        title=series_id,
        units="Index",
        seasonal_adjustment="Seasonally Adjusted",
        frequency=frequency,
        observations=tuple(Observation(date, value) for date, value in pairs),
        source_url=f"https://fred.stlouisfed.org/series/{series_id}",
        retrieved_at="2026-12-22T00:00:00+00:00",
    )


MONTHLY = _series(
    "CPIAUCSL",
    "M",
    [
        ("2024-01-01", 1.0), ("2024-02-01", 2.0), ("2024-03-01", 3.0),
        ("2024-04-01", 4.0), ("2024-05-01", 5.0), ("2024-06-01", 6.0),
        ("2024-07-01", 7.0),
    ],
)

QUARTERLY = _series("GDPC1", "Q", [("2024-01-01", 100.0), ("2024-04-01", 101.0)])


def test_monthly_to_quarterly_takes_the_last_observation_in_each_quarter() -> None:
    (aligned,) = align([MONTHLY], to="Q")
    assert aligned.frequency == "Q"
    assert aligned.dates == ("2024-03-01", "2024-06-01", "2024-07-01"), (
        "period-end means the LAST observation inside each quarter, dated at its own date; "
        "Q3 2024 is partial here and ends at its latest print, July"
    )
    assert aligned.values == (3.0, 6.0, 7.0)


def test_downsampling_never_averages() -> None:
    """Q1's value is March's print, not the mean of Jan/Feb/Mar."""
    (aligned,) = align([MONTHLY], to="Q")
    assert aligned.values[0] == 3.0
    assert aligned.values[0] != pytest.approx((1.0 + 2.0 + 3.0) / 3)


def test_monthly_to_annual_takes_the_last_observation_in_each_year() -> None:
    (aligned,) = align([MONTHLY], to="A")
    assert aligned.dates == ("2024-07-01",)
    assert aligned.values == (7.0,)


def test_a_series_already_at_the_target_frequency_is_returned_unchanged() -> None:
    (aligned,) = align([QUARTERLY], to="Q")
    assert aligned is QUARTERLY


def test_upsampling_is_refused_rather_than_forward_filled() -> None:
    with pytest.raises(ValueError) as caught:
        align([QUARTERLY], to="M")
    message = str(caught.value)
    assert "refusing to upsample Q to M" in message
    assert "invent observations the source never published" in message


def test_aligning_a_mixed_pair_down_to_quarterly_is_the_supported_path() -> None:
    monthly_aligned, quarterly_aligned = align([MONTHLY, QUARTERLY], to="Q")
    assert monthly_aligned.frequency == quarterly_aligned.frequency == "Q"
    assert quarterly_aligned is QUARTERLY


def test_align_to_coarsest_picks_the_slower_frequency() -> None:
    aligned, frequency = align_to_coarsest([MONTHLY, QUARTERLY])
    assert frequency == "Q"
    assert [item.frequency for item in aligned] == ["Q", "Q"]
    assert aligned[0].values == (3.0, 6.0, 7.0)


def test_align_to_coarsest_on_one_frequency_changes_nothing() -> None:
    aligned, frequency = align_to_coarsest([MONTHLY])
    assert frequency == "M"
    assert aligned[0] is MONTHLY


def test_align_to_coarsest_of_nothing_is_empty() -> None:
    assert align_to_coarsest([]) == ([], "")


def test_an_unknown_frequency_cannot_be_aligned() -> None:
    """A keyless install gets no metadata, so this is a real runtime case."""
    unknown = MONTHLY.with_observations(MONTHLY.observations, frequency="")
    with pytest.raises(ValueError) as caught:
        align([unknown], to="Q")
    assert "unknown frequency" in str(caught.value)

    with pytest.raises(ValueError) as caught:
        align_to_coarsest([unknown, QUARTERLY])
    assert "CPIAUCSL" in str(caught.value)


def test_an_unknown_target_frequency_is_rejected() -> None:
    with pytest.raises(ValueError) as caught:
        align([MONTHLY], to="monthly")
    assert "align target must be one of" in str(caught.value)


def test_alignment_output_still_satisfies_the_ascending_invariant() -> None:
    (aligned,) = align([MONTHLY], to="Q")
    assert list(aligned.dates) == sorted(aligned.dates)
