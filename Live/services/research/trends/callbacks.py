"""The Economic Trends screen's callbacks: the explorer chart and the key series cards."""

from __future__ import annotations

from datetime import datetime

import plotly.graph_objects as go
from dash import Input, Output, State, html

from services.research.series import EconomicSeries
from ui.chart_theme import SERIES_COLORS, empty_figure
from ui.figures import figure_class, plain, signed

from .countries import compare_countries
from .explorer import Fetch, TrendRequest, TrendResult, load_trend
from .handoff import add_to_brief, observation_items
from .key_series import WINDOW_YEARS, KeySeriesCard, build_key_series
from .registry import KNOWN_SERIES

#: The chart's hue order is the theme's one series palette (bd ReEquity-3d0.8);
#: its length is what caps the number of comparable series.
MAX_SERIES = len(SERIES_COLORS)

_LABELS = {(choice.source_key, choice.series_id): choice.label for choice in KNOWN_SERIES}


def option_value(source_key: str, series_id: str) -> str:
    return f"{source_key}|{series_id}"


def series_label(series: EconomicSeries) -> str:
    title = series.title or _curated_title(series)
    name = f"{series.source} {series.series_id}"
    if title:
        name = f"{name}: {title}"
    return f"{name} (revised-latest, fetched {series.retrieved_at})"


def _curated_title(series: EconomicSeries) -> str:
    """The registry's label, for a source that returned no title."""
    for (_, series_id), label in _LABELS.items():
        if series_id == series.series_id:
            return label
    return ""


def build_trend_figure(result: TrendResult | None = None) -> go.Figure:
    """One shared y axis, deliberately: a second scale invites false correlation."""
    series = result.series if result else ()
    if not series:
        # Not a bare -1..6 grid: say whether nothing was asked for or
        # nothing came back (bd ReEquity-8j5).
        message = (
            "No series loaded yet."
            if result is None
            else "No data returned for the selected series."
        )
        return empty_figure(message, height=560)
    figure = go.Figure()
    for item, color in zip(series, SERIES_COLORS):
        figure.add_trace(
            go.Scatter(
                x=list(item.dates),
                y=list(item.values),
                mode="lines" if len(item.observations) > 1 else "markers",
                name=series_label(item),
                line={"width": 2, "color": color},
                marker={"size": 8, "color": color},
                hovertemplate=f"{item.source} {item.series_id}: %{{y:,.4~f}}<extra></extra>",
            )
        )
    units = {item.units for item in series}
    figure.update_layout(
        height=560,
        margin={"l": 60, "r": 20, "t": 20, "b": 40},
        showlegend=True,
        legend={"orientation": "v", "x": 0, "y": -0.12, "yanchor": "top"},
        hovermode="x unified",
        yaxis={"title": units.pop() if len(units) == 1 else ""},
    )
    return figure


def render_trend(values, transform, window, *, fetch=None):
    """Figure, series list, notes and errors for one press of Load."""
    return explore(values, transform, window, fetch=fetch)[1]


def explore(values, transform, window, *, fetch=None):
    """The loaded result (None when nothing was selected) and its rendering."""
    values = list(values or [])
    if not values:
        return None, (build_trend_figure(), [], [], [html.Div("Select at least one series.")])

    notes: list[str] = []
    if len(values) > MAX_SERIES:
        notes.append(f"Only the first {MAX_SERIES} selected series are loaded.")
        values = values[:MAX_SERIES]

    selections = tuple(tuple(value.split("|", 1)) for value in values)
    result = load_trend(
        TrendRequest(selections=selections, transform=transform, window=window), fetch=fetch
    )

    notes.extend(result.notes)
    # Not conditional on item.units: FRED states none without an API key.
    if len(result.series) > 1 and transform in ("level", "change", "rolling_mean"):
        notes.append(
            "These series share one axis. If their units differ, "
            "use yoy, pct_change or index_to_100 to compare them."
        )
    return result, _render_result(result, notes, list(result.errors))


def render_country_comparison(source_indicator, countries, transform, *, fetch=None):
    """Figure, series list, notes and errors for one press of Compare countries.

    The same figure builder and the same rendering as the explorer: a country
    comparison is a set of explorer selections, not a second chart.
    """
    source_key, _, indicator = str(source_indicator or "").partition("|")
    comparison = compare_countries(
        source_key, indicator, list(countries or []), transform or "level", fetch=fetch
    )
    errors = list(comparison.result.errors)
    if comparison.missing:
        # Before the per-series detail, so a missing country is the first thing read.
        errors.insert(0, "No data for: " + ", ".join(comparison.missing) + ".")
    return _render_result(
        comparison.result, list(comparison.notes) + list(comparison.result.notes), errors
    )


def _render_result(result: TrendResult, notes: list[str], errors: list[str]):
    listed = [
        html.Div(
            [
                html.A(
                    series_label(item),
                    href=item.source_url,
                    target="_blank",
                    className="newsroom-source-link",
                ),
                html.Span(f" {item.units}" if item.units else ""),
            ]
        )
        for item in result.series
    ]
    return (
        build_trend_figure(result),
        listed,
        [html.Div(note) for note in notes],
        [html.Div(error) for error in errors],
    )


def render_key_series(*, fetch: Fetch | None = None) -> list:
    """One block per group, one card per curated series."""
    groups: dict[str, list] = {}
    for card in build_key_series(fetch=fetch):
        groups.setdefault(card.group, []).append(_key_card(card))
    return [
        html.Div(
            [
                html.Div(group, className="newsroom-label"),
                html.Div(cards, className="newsroom-source-grid"),
            ]
        )
        for group, cards in groups.items()
    ]


def _key_card(card: KeySeriesCard) -> html.Div:
    lines = [html.Div(html.Strong(card.label))]
    if card.error:
        lines.append(html.Div(f"ERROR: {card.error}", style={"color": "var(--negative)"}))
        return html.Div(lines, className="newsroom-source-card")

    warning = {"color": "var(--warning)"}
    # Monthly job changes are whole thousands; everything else is a rate.
    is_change = card.measure == "change"
    digits = 0 if is_change else 2
    if card.value is None:
        lines.append(html.Div(f"UNKNOWN: {card.value_unknown}.", style=warning))
    else:
        # A level is written unsigned; a change carries its sign, and the
        # colour only repeats it (bd ReEquity-3d0.8).
        number = signed(card.value, decimals=0) if is_change else plain(card.value)
        lines.append(
            html.Div(
                f"{number} {card.unit}",
                className=figure_class(
                    card.value if is_change else None, extra="newsroom-panel-title"
                ),
            )
        )
    lines.append(html.Div(f"As of {card.as_of}"))

    if card.change is None:
        lines.append(html.Div("Change: UNKNOWN", style=warning))
    else:
        lines.append(
            html.Div(
                [
                    "Change: ",
                    html.Span(
                        signed(card.change, decimals=digits),
                        className=figure_class(card.change),
                    ),
                    f" {card.change_unit} since {card.change_from}",
                ]
            )
        )

    if card.percentile is None:
        lines.append(
            html.Div(
                f"{WINDOW_YEARS}-year percentile: UNKNOWN ({card.range_unknown}).", style=warning
            )
        )
    else:
        lines.append(
            html.Div(
                f"Percentile {card.percentile:.0f} of {card.window_count} values, "
                f"{card.window_start} to {card.window_end}; "
                f"range {card.low:,.{digits}f} to {card.high:,.{digits}f}"
            )
        )
    lines.extend(html.Div(note, className="newsroom-source-desc") for note in card.notes)
    lines.append(
        html.A(
            f"{card.source_key.upper()} {card.series_id} (revised-latest, fetched {card.retrieved_at})",
            href=card.source_url,
            target="_blank",
            className="newsroom-source-link",
        )
    )
    return html.Div(lines, className="newsroom-source-card")


def register_trends_callbacks(app) -> None:
    @app.callback(
        Output("trends-key-cards", "children"),
        Input("trends-key-load", "n_clicks"),
        prevent_initial_call=True,
    )
    def show_key_series(_clicks):
        return render_key_series()

    @app.callback(
        Output("trends-chart", "figure"),
        Output("trends-series-list", "children"),
        Output("trends-notes", "children"),
        Output("trends-errors", "children"),
        Output("trends-handoff-items", "data"),
        Output("trends-handoff", "disabled"),
        Output("trends-handoff-status", "children"),
        Input("trends-load", "n_clicks"),
        State("trends-series", "value"),
        State("trends-transform", "value"),
        State("trends-window", "value"),
        prevent_initial_call=True,
    )
    def show_trends(_clicks, values, transform, window):
        # A cleared window box is None; 0 makes rolling_mean say why it cannot run.
        window = window if window is not None else 0
        result, rendered = explore(values, transform, window)
        # Built now, from what is on the chart, so the button hands off exactly that.
        items = observation_items(result, transform, window) if result else []
        return (*rendered, items, not items, "")

    @app.callback(
        Output("trends-country-chart", "figure"),
        Output("trends-country-series-list", "children"),
        Output("trends-country-notes", "children"),
        Output("trends-country-errors", "children"),
        Input("trends-country-load", "n_clicks"),
        State("trends-country-indicator", "value"),
        State("trends-country-codes", "value"),
        State("trends-country-transform", "value"),
        prevent_initial_call=True,
    )
    def show_country_comparison(_clicks, indicator, countries, transform):
        return render_country_comparison(indicator, countries, transform)


def register_trends_handoff_callbacks(app) -> None:
    """The one callback that crosses screens: Economic Trends -> Newsroom brief.

    Kept out of ``register_trends_callbacks`` because it writes the Newsroom's
    ``newsroom-brief-store`` and ``newsroom-brief-preview``, so it needs both
    layouts; the app registers it after the Newsroom (bd ReEquity-liz.12.4).
    """

    @app.callback(
        Output("newsroom-brief-store", "data", allow_duplicate=True),
        Output("newsroom-brief-preview", "children", allow_duplicate=True),
        Output("trends-handoff-status", "children", allow_duplicate=True),
        Input("trends-handoff", "n_clicks"),
        State("trends-handoff-items", "data"),
        State("newsroom-brief-store", "data"),
        prevent_initial_call=True,
    )
    def hand_off_to_brief(_clicks, items, brief):
        from services.research.newsroom_callbacks import _brief_markdown

        updated, status = add_to_brief(
            brief, list(items or []), added_at=datetime.now().isoformat(timespec="seconds")
        )
        return updated, _brief_markdown(updated), status
