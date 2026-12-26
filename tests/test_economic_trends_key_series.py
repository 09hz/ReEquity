"""The KEY SERIES panel on Economic Trends (bd ReEquity-liz.12.2).

Every fetch is injected; nothing here touches a network.
"""

from __future__ import annotations

import ast
import inspect
from datetime import date, timedelta

import pytest

from services.research.series import EconomicSeries, Observation
from services.research.trends import key_series
from services.research.trends.callbacks import register_trends_callbacks, render_key_series
from services.research.trends.key_series import KEY_SERIES, build_key_series
from services.research.trends.registry import choices_for
from ui.trends_ui import build_trends_layout


def _months(count, start_year=2016):
    return [f"{start_year + n // 12}-{n % 12 + 1:02d}-01" for n in range(count)]


def _series(series_id, dates, values=None, frequency="M"):
    values = values if values is not None else [100.0 + n for n in range(len(dates))]
    return EconomicSeries(
        source="FRED", series_id=series_id, title="", units="", seasonal_adjustment="",
        frequency=frequency,
        observations=tuple(Observation(d, v) for d, v in zip(dates, values)),
        source_url="https://example.invalid", retrieved_at="2026-01-02T03:04:05+00:00",
    )


def _fake(descriptor, series_id):
    if series_id in ("GDPC1", "DRCCLACBS"):
        return _series(series_id, _months(132)[::3], frequency="Q")
    if series_id in ("DGS2", "DGS10", "BAA10Y"):
        start = date(2016, 1, 1)
        days = [(start + timedelta(days=7 * n)).isoformat() for n in range(560)]
        return _series(series_id, days, frequency="D")
    return _series(series_id, _months(132))


def _replacing(target, replacement):
    return lambda descriptor, series_id: (
        replacement if series_id == target else _fake(descriptor, series_id)
    )


def _card(series_id, series):
    cards = build_key_series(fetch=_replacing(series_id, series))
    return next(card for card in cards if card.series_id == series_id)


def _text(component):
    if isinstance(component, str):
        return component
    if isinstance(component, (list, tuple)):
        return " ".join(_text(child) for child in component)
    return _text(getattr(component, "children", None) or [])


def test_every_curated_series_is_in_the_catalog():
    for spec in KEY_SERIES:
        ids = {choice.series_id for choice in choices_for(spec.source_key)}
        assert spec.series_id in ids, f"{spec.source_key} {spec.series_id} is not in the catalog"
    assert {spec.group for spec in KEY_SERIES} == {"Growth", "Inflation", "Labour", "Rates", "Credit"}


def test_clean_data_fills_every_card():
    for card in build_key_series(fetch=_fake):
        assert not card.error, card.error
        assert card.value is not None and card.change is not None and card.as_of
        assert card.percentile is not None and card.window_start < card.window_end


def test_a_raising_fetch_shows_its_error_and_leaves_the_others():
    def fetch(descriptor, series_id):
        if series_id == "UNRATE":
            raise RuntimeError("FRED answered with an HTML page")
        return _fake(descriptor, series_id)

    cards = build_key_series(fetch=fetch)
    broken = [card for card in cards if card.error]
    assert [card.series_id for card in broken] == ["UNRATE"]
    assert broken[0].value is None
    assert all(card.value is not None for card in cards if not card.error)
    assert "FRED answered with an HTML page" in _text(render_key_series(fetch=fetch))


def test_an_unexpected_failure_inside_the_load_path_still_names_itself(monkeypatch):
    """The except-Exception branch must produce error text, not a blank card.

    load_trend is documented never to raise, so the raising-fetch test above
    exercises the "no series came back" branch and leaves the catch-all
    untested. Blanking the error there passed every other test in this file --
    found by mutation, which is the whole reason this test exists. A card with
    no value and no error reads as "no data" when the truth is "this broke".
    """
    def explode(request, *, fetch=None):
        raise ZeroDivisionError("the load path did something nobody expected")

    monkeypatch.setattr(key_series, "load_trend", explode)

    cards = build_key_series(fetch=lambda descriptor, series_id: None)

    assert cards, "the panel must still render its cards"
    for card in cards:
        assert card.value is None
        assert card.error, f"{card.series_id} is blank with no reason given"
        assert "nobody expected" in card.error


def test_value_and_as_of_come_from_the_last_observation_after_a_gap():
    series = _series("UNRATE", _months(70) + ["2026-05-01"], [4.0] * 70 + [5.5])
    card = _card("UNRATE", series)
    assert (card.value, card.as_of) == (5.5, "2026-05-01")
    assert card.change_from == _months(70)[-1]


def test_a_year_over_year_across_a_missing_month_is_unknown_not_stale():
    dates = _months(132)
    del dates[-13]  # the month the latest point would be compared with
    series = _series("CPIAUCSL", dates)
    card = _card("CPIAUCSL", series)
    assert card.as_of == dates[-1]
    assert card.value is None and card.value_unknown
    assert card.percentile is None
    assert "UNKNOWN" in _text(render_key_series(fetch=_replacing("CPIAUCSL", series)))


def test_a_missing_month_elsewhere_does_not_shift_or_drop_the_comparison():
    dates = _months(132)
    values = [100.0 + n for n in range(132)]
    del dates[-6], values[-6]
    card = _card("CPIAUCSL", _series("CPIAUCSL", dates, values))
    assert card.value == pytest.approx(12 / 219 * 100)
    assert card.change == pytest.approx(12 / 219 * 100 - 12 / 218 * 100)
    assert card.change_from == dates[-2]


def test_year_over_year_is_computed_against_the_same_month():
    card = _card("CPIAUCSL", _series("CPIAUCSL", _months(132)))
    assert card.value == pytest.approx(12 / 219 * 100)
    assert card.change == pytest.approx(12 / 219 * 100 - 12 / 218 * 100)


def test_percentile_is_measured_over_the_stated_window_only():
    # Huge values older than ten years must not move the rank or the range.
    dates = _months(180, start_year=2011)
    values = [1000.0] * 59 + [float(n) for n in range(121)]
    card = _card("UNRATE", _series("UNRATE", dates, values))
    assert (card.window_start, card.window_end) == (dates[59], dates[-1])
    assert card.window_count == 121
    assert (card.low, card.high) == (0.0, 120.0)
    assert card.percentile == pytest.approx(120.5 / 121 * 100)


@pytest.mark.parametrize(
    "dates", [_months(48), ["2016-01-01", "2026-01-01"]], ids=["too-short", "too-sparse"]
)
def test_percentile_is_unknown_with_too_little_history(dates):
    card = _card("UNRATE", _series("UNRATE", dates))
    assert card.value is not None
    assert card.percentile is None and "needs at least" in card.range_unknown


def test_the_panel_loads_through_load_trend(monkeypatch):
    requested = []
    real = key_series.load_trend

    def spy(request, *, fetch=None):
        requested.extend(request.selections)
        return real(request, fetch=fetch)

    monkeypatch.setattr(key_series, "load_trend", spy)
    build_key_series(fetch=_fake)
    # Sorted: the series load concurrently (bd ReEquity-oyh), so call order is
    # not a behaviour. Panel order is, and is pinned by its own test.
    assert sorted(requested) == sorted((spec.source_key, spec.series_id) for spec in KEY_SERIES)

    imported = set()
    for node in ast.walk(ast.parse(inspect.getsource(key_series))):
        if isinstance(node, ast.ImportFrom):
            imported.update(alias.name for alias in node.names)
    assert not {name for name in imported if name.startswith("fetch_")}


def test_every_component_the_callbacks_address_exists_in_the_layout():
    from dash import Dash

    def ids_in(component, found):
        if isinstance(getattr(component, "id", None), str):
            found.add(component.id)
        children = getattr(component, "children", None)
        if not isinstance(children, (list, tuple)):
            children = [] if children is None else [children]
        for child in children:
            ids_in(child, found)
        return found

    app = Dash(__name__, suppress_callback_exceptions=True)
    register_trends_callbacks(app)
    addressed = set()
    for output_spec, spec in app.callback_map.items():
        addressed.update(d["id"] for d in list(spec["inputs"]) + list(spec.get("state", [])))
        addressed.update(t.rsplit(".", 1)[0] for t in output_spec.strip(".").split("..."))

    assert {"trends-key-load", "trends-key-cards"} <= addressed
    assert not addressed - ids_in(build_trends_layout(), set())
