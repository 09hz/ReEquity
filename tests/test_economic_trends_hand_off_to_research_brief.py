"""A trend observation becomes research-brief evidence through the existing bridges.

bd ReEquity-liz.12.4. Every fetch is injected; nothing here touches a network.
"""

from __future__ import annotations

from datetime import datetime, timezone

from services.research.brief_ai_handoff import brief_to_strategy_ai_context
from services.research.evidence_recency import recency_profile, recency_weight
from services.research.newsroom_evidence_bridge import build_newsroom_evidence_packet
from services.research.series import EconomicSeries, Observation
from services.research.trends.callbacks import explore
from services.research.trends.handoff import KIND, add_to_brief, observation_items

FETCHED = "2026-12-29T09:00:00+00:00"
LAST_YEAR = f"{datetime.now(timezone.utc).year - 1}-01-01"


def _annual_worldbank(series_id, descriptor=None):
    years = [f"{year}-01-01" for year in range(int(LAST_YEAR[:4]) - 5, int(LAST_YEAR[:4]) + 1)]
    return EconomicSeries(
        source="World Bank",
        series_id="USA/FP.CPI.TOTL.ZG",
        title="Inflation, consumer prices (annual %)",
        units="",
        seasonal_adjustment="",
        frequency="A",
        observations=tuple(Observation(date, 2.0 + n) for n, date in enumerate(years)),
        source_url="https://data.worldbank.org/indicator/FP.CPI.TOTL.ZG?locations=USA",
        retrieved_at=FETCHED,
    )


def _monthly_fred(descriptor, series_id):
    months = [f"2025-{m:02d}-01" for m in range(1, 13)] + [f"2026-{m:02d}-01" for m in range(1, 12)]
    return EconomicSeries(
        source="FRED",
        series_id=series_id,
        title="Consumer Price Index",
        units="Index",
        seasonal_adjustment="SA",
        frequency="M",
        observations=tuple(Observation(date, 300.0 + n) for n, date in enumerate(months)),
        source_url=f"https://fred.stlouisfed.org/series/{series_id}",
        retrieved_at=FETCHED,
    )


def _items(values, transform, fetch, window=3):
    result, _rendered = explore(values, transform, window, fetch=fetch)
    return result, observation_items(result, transform, window)


def test_the_handed_off_value_is_the_last_point_on_the_chart_as_transformed():
    result, (item,) = _items(["fred|CPIAUCSL"], "yoy", _monthly_fred)
    charted = result.series[0].observations[-1]
    assert (item["latest_date"], item["latest_value"]) == (charted.date, charted.value)
    assert item["latest_date"] == "2026-11-01"
    assert "Percent change from year ago" in item["title"]
    assert item["metadata"]["transform"] == "yoy"
    assert item["units"] == "Percent change from year ago"


def test_the_payload_carries_value_transform_label_and_fetched_at():
    _result, (item,) = _items(
        ["worldbank|USA/FP.CPI.TOTL.ZG"], "level", lambda d, s: _annual_worldbank(s)
    )
    assert item["kind"] == KIND and item["source_type"] == "official"
    assert item["metadata"]["retrieved_at"] == FETCHED
    assert item["metadata"]["transform_label"] == "Level"
    assert item["metadata"]["revision_basis"]
    assert item["frequency"] == item["metadata"]["frequency"] == "annual"


def test_the_evidence_bridge_ages_the_observation_not_the_fetch():
    _result, items = _items(
        ["worldbank|USA/FP.CPI.TOTL.ZG"], "level", lambda d, s: _annual_worldbank(s)
    )
    (evidence,) = build_newsroom_evidence_packet(items, question="inflation")["items"]
    assert evidence["published_at"] == LAST_YEAR
    assert evidence["series_id"] == "USA/FP.CPI.TOTL.ZG"
    assert evidence["source_type"] == "official"


def test_a_current_annual_print_is_weighed_as_annual_not_as_a_stale_month():
    _result, items = _items(
        ["worldbank|USA/FP.CPI.TOTL.ZG"], "level", lambda d, s: _annual_worldbank(s)
    )
    (evidence,) = build_newsroom_evidence_packet(items, question="inflation")["items"]
    profile = recency_profile(
        source_type=evidence["source_type"],
        kind=evidence["kind"],
        frequency=evidence["metadata"]["frequency"],
        series_id=evidence["series_id"],
    )
    assert profile.name == "series_annual"
    assert recency_weight(evidence["published_at"], profile) > 0.5


def test_the_series_layer_frequency_codes_choose_a_series_profile():
    expected = {
        "D": "series_daily",
        "W": "series_weekly",
        "M": "series_monthly",
        "Q": "series_quarterly",
        "A": "series_annual",
    }
    for code, name in expected.items():
        assert recency_profile(frequency=code, series_id="X").name == name


def test_the_strategy_ai_handoff_shows_value_date_and_fetch_time():
    _result, items = _items(["fred|CPIAUCSL"], "yoy", _monthly_fred)
    brief, _status = add_to_brief([], items, added_at="2026-12-29T10:00:00")
    context = brief_to_strategy_ai_context(brief)
    assert "Latest observation: 2026-11-01 = " in context
    assert "Percent change from year ago" in context
    assert f"fetched {FETCHED}" in context
    assert "Units/frequency: Percent change from year ago; monthly" in context


def test_adding_appends_to_the_existing_brief_and_says_where():
    existing = [{"title": "A news item", "source": "Reuters"}]
    _result, items = _items(["fred|CPIAUCSL", "fred|PCEPI"], "level", _monthly_fred)
    brief, status = add_to_brief(existing, items, added_at="2026-12-29T10:00:00")
    assert brief[0] == existing[0] and len(brief) == 3
    assert [item["brief_added_sequence"] for item in brief[1:]] == [2, 3]
    assert all(item["brief_user_selected"] for item in brief[1:])
    assert "items 2-3 of 3" in status and "Newsroom" in status


def test_nothing_loaded_adds_nothing_and_says_so():
    existing = [{"title": "kept"}]
    brief, status = add_to_brief(existing, [], added_at="2026-12-29T10:00:00")
    assert brief == existing
    assert status.startswith("Nothing to add")


def test_no_selection_yields_nothing_to_hand_off():
    result, _rendered = explore([], "level", 3)
    assert result is None


def _ids_in(component, found):
    if isinstance(getattr(component, "id", None), str):
        found.add(component.id)
    children = getattr(component, "children", None)
    if not isinstance(children, (list, tuple)):
        children = [] if children is None else [children]
    for child in children:
        _ids_in(child, found)
    return found


def test_the_handoff_writes_the_newsroom_brief_and_every_id_it_names_exists():
    """suppress_callback_exceptions hides a misspelt id, so compare the two sides."""
    from dash import Dash

    from services.research.trends.callbacks import register_trends_handoff_callbacks
    from ui.newsroom_ui import build_newsroom_tab, build_research_brief_store
    from ui.trends_ui import build_trends_layout

    app = Dash(__name__, suppress_callback_exceptions=True)
    register_trends_handoff_callbacks(app)
    ((outputs, spec),) = app.callback_map.items()
    addressed = {d["id"] for d in list(spec["inputs"]) + list(spec.get("state", []))}
    written = {t.rsplit(".", 1)[0].split("@")[0] for t in outputs.strip(".").split("...")}
    assert "newsroom-brief-store" in written
    layout = (
        _ids_in(build_trends_layout(), set())
        | _ids_in(build_newsroom_tab(), set())
        | _ids_in(build_research_brief_store(), set())
    )
    assert not (addressed | written) - layout


def test_the_brief_store_is_not_inside_a_tab_that_unmounts(app_module):
    """A session Store in an unmounted tab restores its old copy when it remounts.

    Measured in a browser: with the store in the Newsroom tab, an observation
    handed off from Economic Trends vanished as soon as the Newsroom was opened.
    """
    from dash import dcc

    def tabs_holding(component, inside_tab, found):
        if getattr(component, "id", None) == "newsroom-brief-store":
            found.append(inside_tab)
        inside_tab = inside_tab or isinstance(component, dcc.Tab)
        children = getattr(component, "children", None)
        if not isinstance(children, (list, tuple)):
            children = [] if children is None else [children]
        for child in children:
            tabs_holding(child, inside_tab, found)
        return found

    assert tabs_holding(app_module.app.layout, False, []) == [False]


def test_a_series_the_source_left_untitled_gets_its_curated_label():
    def untitled(descriptor, series_id):
        series = _monthly_fred(descriptor, series_id)
        from dataclasses import replace

        return replace(series, title="")

    _result, (item,) = _items(["fred|UNRATE"], "level", untitled)
    assert item["title"] == "UNRATE: Unemployment Rate (Level)"
