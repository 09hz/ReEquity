"""The Economic Trends explorer, tested against the contract it was built to.

Written by the orchestrator, NOT by the agent that wrote the explorer, because
tests authored by the implementer encode the implementer's misunderstandings.
The behaviours asserted here are the ones the brief made load-bearing, and each
one is pinned to the measured defect that motivated it:

* transforms.py and align.py shipped in bd ReEquity-liz.11 with tests and no
  live caller -- the services/research_loop/bars_adapter.py shape AGENTS.md
  rule 4 forbids. ``test_transform_is_really_applied`` and
  ``test_mixed_frequency_overlay_downsamples_and_says_so`` fail if the explorer
  stops routing through them, so "integrated" is checked rather than claimed.
* BLS success parsing and ALL BEA parsing have never seen a live response, so a
  fetcher WILL raise in the field. A raise must reach the screen as an error
  string, never an empty chart that reads like "no data".
* IMF has fetch_series=None on purpose (bd ReEquity-5x7). Selecting it must say
  why, not silently vanish.
"""
from __future__ import annotations

import pytest

from services.research import sources
from services.research.series import EconomicSeries, Observation
from services.research.trends.explorer import TRANSFORMS, TrendRequest, load_trend
from services.research.trends.registry import KNOWN_SERIES, choices_for
from ui.navigation import SCREEN_GROUPS, group_of


def _series(
    *,
    source: str = "FRED",
    series_id: str = "TEST",
    frequency: str = "M",
    dates: tuple[str, ...] = (),
    start_value: float = 100.0,
) -> EconomicSeries:
    observations = tuple(
        Observation(date=date, value=start_value + index) for index, date in enumerate(dates)
    )
    return EconomicSeries(
        source=source,
        series_id=series_id,
        title=f"{series_id} test series",
        units="Index",
        seasonal_adjustment="SA",
        frequency=frequency,
        observations=observations,
        source_url="https://example.invalid/series",
        retrieved_at="2026-12-23T00:00:00Z",
    )


def _monthly(count: int = 30) -> EconomicSeries:
    dates = tuple(f"{2024 + (month // 12)}-{month % 12 + 1:02d}-01" for month in range(count))
    return _series(series_id="MONTHLY", frequency="M", dates=dates)


def _quarterly(count: int = 10) -> EconomicSeries:
    dates = tuple(f"{2024 + (index // 4)}-{(index % 4) * 3 + 1:02d}-01" for index in range(count))
    return _series(source="BEA", series_id="QUARTERLY", frequency="Q", dates=dates)


# --------------------------------------------------------------------------
# Failures reach the screen
# --------------------------------------------------------------------------


def test_unknown_transform_is_an_error_not_a_key_error() -> None:
    result = load_trend(
        TrendRequest(selections=(("fred", "CPIAUCSL"),), transform="detrend"),
        fetch=lambda descriptor, series_id: _monthly(),
    )
    assert result.series == ()
    assert len(result.errors) == 1
    assert "detrend" in result.errors[0]


def test_unregistered_source_names_itself_in_the_error() -> None:
    result = load_trend(
        TrendRequest(selections=(("bloomberg", "SPX"),)),
        fetch=lambda descriptor, series_id: _monthly(),
    )
    assert result.series == ()
    assert any("bloomberg" in error for error in result.errors)


def test_a_source_without_a_series_fetcher_explains_itself() -> None:
    """IMF is the live case: fetch_series is None by measurement, not oversight."""
    imf = sources.get("imf")
    assert imf is not None and not imf.has_series, (
        "IMF gained a series fetcher. If a real endpoint was found this test should "
        "move to another fetcher-less source (bd ReEquity-5x7), not be deleted."
    )

    result = load_trend(
        TrendRequest(selections=(("imf", "NGDP_RPCH"),)),
        fetch=lambda descriptor, series_id: _monthly(),
    )
    assert result.series == ()
    assert len(result.errors) == 1, "a fetcher-less source must not be silently skipped"
    assert "NGDP_RPCH" in result.errors[0]


def test_a_raising_fetcher_becomes_a_visible_error_carrying_its_message() -> None:
    def explode(descriptor, series_id):
        raise RuntimeError("BEA: a key is required and none was provided")

    result = load_trend(TrendRequest(selections=(("bea", "NIPA/T10101/1"),)), fetch=explode)

    assert result.series == (), "a failed fetch must not render as an empty chart"
    assert len(result.errors) == 1
    assert "a key is required" in result.errors[0]


def test_an_empty_response_is_an_error_not_an_empty_chart() -> None:
    result = load_trend(
        TrendRequest(selections=(("fred", "CPIAUCSL"),)),
        fetch=lambda descriptor, series_id: _series(frequency="M", dates=()),
    )
    assert result.series == ()
    assert any("no observations" in error for error in result.errors)


def test_one_bad_selection_does_not_lose_the_good_one() -> None:
    def fetch(descriptor, series_id):
        if series_id == "BAD":
            raise ValueError("parser failed")
        return _monthly()

    result = load_trend(
        TrendRequest(selections=(("fred", "BAD"), ("fred", "GOOD"))), fetch=fetch
    )

    assert len(result.series) == 1
    assert result.series[0].series_id == "MONTHLY"
    assert len(result.errors) == 1


# --------------------------------------------------------------------------
# transforms.py and align.py are on the live call path (AGENTS.md rule 4)
# --------------------------------------------------------------------------


@pytest.mark.parametrize("name", sorted(TRANSFORMS))
def test_every_offered_transform_actually_runs(name: str) -> None:
    result = load_trend(
        TrendRequest(selections=(("fred", "CPIAUCSL"),), transform=name, window=3),
        fetch=lambda descriptor, series_id: _monthly(),
    )
    assert result.errors == (), f"{name} is offered in the UI but fails on a clean series"
    assert result.series, f"{name} produced nothing"


def test_transform_is_really_applied_not_just_named() -> None:
    """yoy must change the numbers. Returning the input would pass a shape test."""
    raw = _monthly(30)
    result = load_trend(
        TrendRequest(selections=(("fred", "CPIAUCSL"),), transform="yoy"),
        fetch=lambda descriptor, series_id: raw,
    )
    assert result.errors == ()
    transformed = result.series[0]
    assert transformed.values != raw.values
    # 12-month lag on a +1/month ramp from 100: every point is 12/level percent.
    assert transformed.values[0] == pytest.approx(12.0)
    assert len(transformed.observations) == len(raw.observations) - 12


def test_rolling_mean_honours_the_requested_window() -> None:
    raw = _monthly(12)
    three = load_trend(
        TrendRequest(selections=(("fred", "X"),), transform="rolling_mean", window=3),
        fetch=lambda descriptor, series_id: raw,
    )
    six = load_trend(
        TrendRequest(selections=(("fred", "X"),), transform="rolling_mean", window=6),
        fetch=lambda descriptor, series_id: raw,
    )
    assert three.errors == () and six.errors == ()
    assert len(three.series[0].observations) > len(six.series[0].observations), (
        "a wider window must consume more of the series; window is being ignored"
    )


def test_mixed_frequency_overlay_downsamples_and_says_so() -> None:
    """align.py REFUSES upsampling, so the monthly series must come down to Q.

    The note is part of the contract: 'mentioned in a docstring' is not telling
    the user which series was resampled.
    """
    def fetch(descriptor, series_id):
        return _monthly(36) if series_id == "M" else _quarterly(12)

    result = load_trend(
        TrendRequest(selections=(("fred", "M"), ("bea", "Q"))), fetch=fetch
    )

    assert result.errors == ()
    assert result.frequency == "Q"
    assert {item.frequency for item in result.series} == {"Q"}
    assert result.notes, "a downsample happened and nothing told the user"
    note = " ".join(result.notes)
    assert "MONTHLY" in note, "the note must name WHICH series was resampled"
    assert "quarterly" in note.lower(), "the note must name the target frequency"


def test_single_series_keeps_its_own_frequency() -> None:
    result = load_trend(
        TrendRequest(selections=(("fred", "DGS10"),)),
        fetch=lambda descriptor, series_id: _series(
            frequency="D", dates=("2026-01-02", "2026-01-03", "2026-01-04")
        ),
    )
    assert result.frequency == "D"
    assert result.notes == () or all("downsampled" not in note for note in result.notes)


# --------------------------------------------------------------------------
# The registry does not become a second source-identity vocabulary
# --------------------------------------------------------------------------


def test_every_curated_series_belongs_to_a_source_that_can_chart() -> None:
    assert KNOWN_SERIES, "the explorer offers nothing to pick"
    for choice in KNOWN_SERIES:
        descriptor = sources.get(choice.source_key)
        assert descriptor is not None, f"{choice.source_key} is not in the source catalog"
        assert descriptor.has_series, (
            f"{choice.source_key} is offered on the Trends screen but has no fetch_series; "
            "picking it would do nothing"
        )


def test_curated_series_come_from_the_catalog_not_a_parallel_table() -> None:
    """bd ReEquity-lce / test_source_identity_has_one_home: one home for keys."""
    for descriptor in sources.all_sources():
        for entry in descriptor.series_catalog:
            assert any(
                choice.source_key == descriptor.key and choice.series_id == entry.series_id
                for choice in KNOWN_SERIES
            ), f"{descriptor.key} {entry.series_id} is in the catalog but not offered"
    assert len(KNOWN_SERIES) == sum(
        len(descriptor.series_catalog) for descriptor in sources.all_sources()
    ), "KNOWN_SERIES has entries the source catalog does not own"


def test_choices_for_accepts_an_alias() -> None:
    assert choices_for("world_bank") == choices_for("worldbank") != ()


def test_every_component_the_callback_addresses_exists_in_the_layout() -> None:
    """A callback naming an id the layout lacks is silent, not loud.

    Live/app.py sets suppress_callback_exceptions=True, so a typo'd or renamed
    id produces a screen whose Load button does nothing and no error anywhere
    (bd ReEquity-37j.3). Compare the two sides directly instead.
    """
    from dash import Dash

    from services.research.trends.callbacks import register_trends_callbacks
    from ui.trends_ui import build_trends_layout

    def ids_in(component, found=None):
        found = set() if found is None else found
        component_id = getattr(component, "id", None)
        if isinstance(component_id, str):
            found.add(component_id)
        children = getattr(component, "children", None)
        if isinstance(children, (list, tuple)):
            for child in children:
                ids_in(child, found)
        elif children is not None:
            ids_in(children, found)
        return found

    layout_ids = ids_in(build_trends_layout())

    app = Dash(__name__, suppress_callback_exceptions=True)
    register_trends_callbacks(app)
    addressed: set[str] = set()
    for output_spec, spec in app.callback_map.items():
        for dependency in list(spec["inputs"]) + list(spec.get("state", [])):
            addressed.add(dependency["id"])
        for token in output_spec.strip(".").split("..."):
            addressed.add(token.rsplit(".", 1)[0])

    assert addressed, "no callback was registered at all"
    missing = {name for name in addressed if name} - layout_ids
    assert not missing, (
        f"the Trends callback addresses ids the Trends layout does not render: {sorted(missing)}"
    )


def test_the_trends_screen_is_reachable() -> None:
    """A screen missing from SCREEN_GROUPS renders but cannot be navigated to."""
    assert group_of("trends") == "research"
    assert "trends" in dict((value, screens) for value, _, screens in SCREEN_GROUPS)["research"]
