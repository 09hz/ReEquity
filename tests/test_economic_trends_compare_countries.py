"""One indicator across several countries, World Bank only.

bd ReEquity-liz.12.3. Every fetch is injected; nothing here touches a network.
"""

from __future__ import annotations

from services.research import sources
from services.research.series import EconomicSeries, Observation, WorldBankSeriesError
from services.research.trends.callbacks import render_country_comparison
from services.research.trends.countries import (
    MAX_COUNTRIES,
    compare_countries,
    country_sources,
    coverage_statement,
)

GDP = "NY.GDP.MKTP.CD"
YEARS = tuple(f"{year}-01-01" for year in range(2015, 2025))


def _series(series_id: str) -> EconomicSeries:
    return EconomicSeries(
        source="World Bank",
        series_id=series_id,
        title="GDP (current US$)",
        units="",
        seasonal_adjustment="",
        frequency="A",
        observations=tuple(Observation(date, 100.0 + n) for n, date in enumerate(YEARS)),
        source_url="https://example.invalid",
        retrieved_at="2026-12-29T00:00:00+00:00",
    )


class RecordingFetch:
    """Answers every country but the ones listed as absent, and records the ids asked for."""

    def __init__(self, absent: tuple[str, ...] = ()):
        self.absent = absent
        self.asked: list[tuple[str, str]] = []

    def __call__(self, descriptor, series_id):
        self.asked.append((descriptor.key, series_id))
        if series_id.split("/")[0] in self.absent:
            raise WorldBankSeriesError(
                f"No numeric World Bank observations returned for {series_id}."
            )
        return _series(series_id)


def _worldbank_key() -> str:
    (source,) = country_sources()
    return source.key


def test_world_bank_is_the_only_source_that_compares_countries():
    assert [source.display_name for source in country_sources()] == ["World Bank"]


def test_a_country_list_becomes_one_world_bank_series_id_each():
    fetch = RecordingFetch()
    comparison = compare_countries(_worldbank_key(), GDP, ["usa", "JPN", "DEU"], fetch=fetch)
    assert [series_id for _, series_id in fetch.asked] == [f"USA/{GDP}", f"JPN/{GDP}", f"DEU/{GDP}"]
    assert {key for key, _ in fetch.asked} == {_worldbank_key()}
    assert [item.series_id for item in comparison.result.series] == [
        f"USA/{GDP}",
        f"JPN/{GDP}",
        f"DEU/{GDP}",
    ]
    assert comparison.missing == () and comparison.result.errors == ()


def test_a_country_with_no_data_is_reported_not_dropped():
    comparison = compare_countries(
        _worldbank_key(), GDP, ["USA", "JPN"], fetch=RecordingFetch(absent=("JPN",))
    )
    assert [item.series_id for item in comparison.result.series] == [f"USA/{GDP}"]
    assert comparison.missing == ("Japan (JPN)",)
    assert any(f"JPN/{GDP}" in error for error in comparison.result.errors)


def test_the_screen_names_the_missing_country_first():
    figure, listed, _notes, errors = render_country_comparison(
        f"{_worldbank_key()}|{GDP}", ["USA", "JPN"], "level", fetch=RecordingFetch(absent=("JPN",))
    )
    assert len(figure.data) == 1 and len(listed) == 1
    assert errors[0].children == "No data for: Japan (JPN)."


def test_a_source_that_is_not_split_by_country_is_refused():
    fetch = RecordingFetch()
    for key in [source.key for source in sources.all_sources() if source not in country_sources()]:
        comparison = compare_countries(key, GDP, ["USA", "JPN"], fetch=fetch)
        assert comparison.result.series == ()
        assert "cannot compare countries" in comparison.result.errors[0]
    assert fetch.asked == []


def test_a_source_without_a_series_fetcher_is_refused_even_if_it_is_global():
    no_fetcher = [
        s for s in sources.all_sources() if s.category == "global_macro" and not s.has_series
    ]
    assert no_fetcher, "expected at least one global source with no series fetcher (IMF)"
    for source in no_fetcher:
        comparison = compare_countries(source.key, GDP, ["USA"], fetch=RecordingFetch())
        assert comparison.result.series == () and comparison.result.errors


def test_the_coverage_statement_claims_only_the_capable_source():
    statement = coverage_statement()
    assert statement.startswith("Country comparison uses World Bank indicators only.")
    for source in sources.all_sources():
        if not source.has_series:
            assert (source.selector_label or source.display_name) not in statement


def test_more_countries_than_colours_are_cut_and_named():
    codes = ["USA", "CHN", "JPN", "DEU", "GBR", "FRA", "ITA", "CAN", "IND", "BRA"]
    comparison = compare_countries(_worldbank_key(), GDP, codes, fetch=RecordingFetch())
    assert len(comparison.result.series) == MAX_COUNTRIES
    assert "India (IND)" in comparison.notes[0] and "Brazil (BRA)" in comparison.notes[0]


def test_no_countries_is_an_error_not_an_empty_chart():
    comparison = compare_countries(_worldbank_key(), GDP, [], fetch=RecordingFetch())
    assert comparison.result.errors == ("Choose at least one country.",)


def test_the_comparison_goes_through_the_explorer_transforms():
    comparison = compare_countries(_worldbank_key(), GDP, ["USA"], "change", fetch=RecordingFetch())
    assert set(comparison.result.series[0].values) == {1.0}
