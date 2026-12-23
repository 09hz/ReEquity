"""An EconomicSeries cannot hold out-of-order observations (bd ReEquity-liz.11).

Three FRED fetchers disagreed on observation ORDER and nothing in the shape
said which convention you held: ``research_analyst_gap_fill`` asked FRED for
``sort_order=desc`` and read ``[0]`` as latest, while ``evidence_hydration``
read ``[-1]``. The model closes that by making the wrong order
UNREPRESENTABLE, not merely documented, so these tests are about the raise.

Offline. Nothing here constructs a fetch.
"""

from __future__ import annotations

import dataclasses

import pytest

from services.research.series import REVISED_LATEST, EconomicSeries, Observation


def _series(dates: list[str], **overrides) -> EconomicSeries:
    fields = dict(
        source="FRED",
        series_id="TESTSERIES",
        title="Test series",
        units="Index 1982-1984=100",
        seasonal_adjustment="Seasonally Adjusted",
        frequency="M",
        observations=tuple(Observation(date=date, value=float(index)) for index, date in enumerate(dates)),
        source_url="https://fred.stlouisfed.org/series/TESTSERIES",
        retrieved_at="2026-12-22T00:00:00+00:00",
    )
    fields.update(overrides)
    return EconomicSeries(**fields)


def test_ascending_dates_are_accepted() -> None:
    series = _series(["2025-01-01", "2025-02-01", "2025-03-01"])
    assert series.dates == ("2025-01-01", "2025-02-01", "2025-03-01")
    assert series.first_observation is not None and series.first_observation.date == "2025-01-01"
    assert series.last_observation is not None and series.last_observation.date == "2025-03-01"


def test_descending_dates_are_rejected() -> None:
    with pytest.raises(ValueError) as caught:
        _series(["2025-03-01", "2025-02-01", "2025-01-01"])
    assert "must ascend by date" in str(caught.value)
    assert "'2025-02-01' after '2025-03-01'" in str(caught.value)


def test_duplicate_dates_are_rejected() -> None:
    with pytest.raises(ValueError) as caught:
        _series(["2025-01-01", "2025-01-01"])
    assert "no duplicates" in str(caught.value)


def test_one_out_of_place_date_in_the_middle_is_rejected() -> None:
    """A single swapped pair, which a sort-free merge of two sources produces."""
    with pytest.raises(ValueError):
        _series(["2025-01-01", "2025-03-01", "2025-02-01", "2025-04-01"])


def test_an_empty_series_is_legal_and_has_no_endpoints() -> None:
    series = _series([])
    assert series.observations == ()
    assert series.first_observation is None
    assert series.last_observation is None


def test_the_invariant_survives_dataclasses_replace() -> None:
    """``replace`` re-runs ``__post_init__``, so a derived series is checked too.

    This is the property transforms rely on: they build their output with
    ``with_observations`` and get the order check for free.
    """
    series = _series(["2025-01-01", "2025-02-01"])
    with pytest.raises(ValueError):
        dataclasses.replace(
            series,
            observations=(Observation("2025-02-01", 1.0), Observation("2025-01-01", 0.0)),
        )


def test_with_observations_rejects_a_bad_order() -> None:
    series = _series(["2025-01-01", "2025-02-01"])
    with pytest.raises(ValueError):
        series.with_observations((Observation("2025-02-01", 1.0), Observation("2025-01-01", 0.0)))


def test_a_non_observation_row_is_rejected_by_type() -> None:
    """The old shape was list[dict]; passing one in must not silently work."""
    with pytest.raises(TypeError) as caught:
        _series([], observations=({"date": "2025-01-01", "value": 1.0},))
    assert "not an Observation" in str(caught.value)


def test_an_unknown_frequency_spelling_is_rejected() -> None:
    with pytest.raises(ValueError) as caught:
        _series(["2025-01-01"], frequency="monthly")
    assert "frequency 'monthly'" in str(caught.value)


def test_empty_frequency_is_allowed_for_an_unknown_source() -> None:
    """A keyless install gets no metadata, so "" must be constructible."""
    assert _series(["2025-01-01"], frequency="").frequency == ""


def test_revision_basis_defaults_to_revised_latest_and_is_surfaceable() -> None:
    """Out of scope does not mean invisible: a consumer must be able to say so."""
    series = _series(["2025-01-01"])
    assert series.revision_basis == REVISED_LATEST == "revised-latest"


def test_vintage_defaults_to_none_for_every_source_in_this_slice() -> None:
    series = _series(["2025-01-01", "2025-02-01"])
    assert [row.vintage for row in series.observations] == [None, None]
