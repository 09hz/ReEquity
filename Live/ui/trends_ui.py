"""Layout of the Economic Trends screen.

Reuses the Newsroom panel classes; the screen adds no CSS of its own.
"""

from __future__ import annotations

from dash import dcc, html

from services.research.trends.callbacks import build_trend_figure, option_value
from services.research.trends.countries import MAX_COUNTRIES, country_sources, coverage_statement
from services.research.trends.explorer import TRANSFORM_LABELS, TRANSFORMS
from services.research.trends.key_series import WINDOW_YEARS
from services.research.trends.registry import chartable_sources, choices_for
from ui.chart_theme import empty_panel_message

def _series_options() -> list[dict[str, str]]:
    return [
        {
            "label": f"{source.selector_label or source.display_name} · {choice.group} · {choice.label}",
            "value": option_value(source.key, choice.series_id),
        }
        for source in chartable_sources()
        for choice in choices_for(source.key)
    ]


def _key_series_panel():
    return html.Div(
        className="newsroom-panel",
        children=[
            html.H3("Key series", className="newsroom-panel-title"),
            html.Div(
                "Growth, inflation, labour, rates and credit, each as of its last observation. "
                f"The percentile ranks the current value within up to {WINDOW_YEARS} years "
                "of history; ties count half.",
                className="newsroom-panel-subtitle",
            ),
            html.Div(
                html.Button("Load key series", id="trends-key-load", n_clicks=0,
                            className="newsroom-btn"),
                className="newsroom-button-row",
            ),
            dcc.Loading(
                html.Div(
                    empty_panel_message("Not loaded yet. Press Load key series."),
                    id="trends-key-cards",
                )
            ),
        ],
    )


def _country_panel():
    """One indicator across countries, for the sources whose ids carry a country."""
    capable = country_sources()
    indicators = [
        {
            "label": f"{source.selector_label or source.display_name} · {entry.group} · {entry.label}",
            "value": option_value(source.key, entry.series_id),
        }
        for source in capable
        if source.country_series
        for entry in source.country_series.indicators
    ]
    countries = {
        code: name
        for source in capable
        if source.country_series
        for code, name in source.country_series.countries
    }
    # rolling_mean needs a window this panel has no box for.
    transforms = [name for name in TRANSFORMS if name != "rolling_mean"]
    return html.Div(
        className="newsroom-panel",
        children=[
            html.H3("Compare countries", className="newsroom-panel-title"),
            html.Div(coverage_statement(), className="newsroom-panel-subtitle"),
            html.Label("Indicator", className="newsroom-label"),
            dcc.Dropdown(
                id="trends-country-indicator",
                options=indicators,
                value=indicators[0]["value"] if indicators else None,
                clearable=False,
                disabled=not indicators,
                className="textColor field-lg",
            ),
            html.Label(f"Countries (up to {MAX_COUNTRIES})", className="newsroom-label"),
            dcc.Dropdown(
                id="trends-country-codes",
                options=[{"label": f"{name} ({code})", "value": code} for code, name in countries.items()],
                value=[],
                multi=True,
                disabled=not indicators,
                className="textColor field-lg",
                placeholder="Pick two or more countries",
            ),
            html.Label("Transform", className="newsroom-label"),
            dcc.Dropdown(
                id="trends-country-transform",
                options=[{"label": TRANSFORM_LABELS[name], "value": name} for name in transforms],
                value="level",
                clearable=False,
                searchable=False,
                className="textColor field-sm",
            ),
            html.Div(
                html.Button("Compare countries", id="trends-country-load", n_clicks=0,
                            className="newsroom-btn", disabled=not indicators),
                className="newsroom-button-row",
            ),
            dcc.Loading(
                [
                    html.Div(id="trends-country-errors", className="newsroom-status",
                             style={"color": "var(--negative-text)"}),
                    html.Div(id="trends-country-notes", className="newsroom-status",
                             style={"color": "var(--warning-text)"}),
                    dcc.Graph(id="trends-country-chart", figure=build_trend_figure()),
                    html.Div(id="trends-country-series-list"),
                ]
            ),
        ],
    )


def build_trends_layout():
    return html.Div(
        className="newsroom-page",
        children=[
            html.Div(
                className="newsroom-hero",
                children=[
                    html.Div("Economic Trends", className="newsroom-title"),
                    html.Div(
                        "Overlay official economic series. Values are the latest revised figures, "
                        "not what was first published.",
                        className="newsroom-subtitle",
                    ),
                ],
            ),
            _key_series_panel(),
            html.Div(
                className="newsroom-panel",
                children=[
                    html.Label("Series", className="newsroom-label"),
                    dcc.Dropdown(
                        id="trends-series",
                        options=_series_options(),
                        value=[],
                        multi=True,
                        className="textColor field-lg",
                        placeholder="Pick one or more series",
                    ),
                    html.Label("Transform", className="newsroom-label"),
                    dcc.Dropdown(
                        id="trends-transform",
                        options=[{"label": TRANSFORM_LABELS[name], "value": name} for name in TRANSFORMS],
                        value="level",
                        clearable=False,
                        searchable=False,
                        className="textColor field-sm",
                    ),
                    html.Label("Rolling mean window (observations)", className="newsroom-label"),
                    dcc.Input(
                        id="trends-window", type="number", min=1, step=1, value=3,
                        className="newsroom-input field-num",
                    ),
                    html.Div(
                        html.Button("Load", id="trends-load", n_clicks=0, className="newsroom-btn"),
                        className="newsroom-button-row",
                    ),
                ],
            ),
            html.Div(
                className="newsroom-panel",
                children=[
                    dcc.Loading(
                        [
                            html.Div(id="trends-errors", className="newsroom-status",
                                     style={"color": "var(--negative-text)"}),
                            html.Div(id="trends-notes", className="newsroom-status",
                                     style={"color": "var(--warning-text)"}),
                            dcc.Graph(id="trends-chart", figure=build_trend_figure()),
                            html.Div(id="trends-series-list"),
                        ]
                    ),
                    dcc.Store(id="trends-handoff-items", data=[]),
                    html.Div(
                        html.Button("Add latest values to research brief", id="trends-handoff",
                                    n_clicks=0, disabled=True, className="newsroom-btn"),
                        className="newsroom-button-row",
                    ),
                    html.Div(
                        "Adds the last point of each charted series, as transformed, to the "
                        "Newsroom research brief. No AI is called.",
                        className="newsroom-help-text",
                    ),
                    html.Div(id="trends-handoff-status", className="newsroom-status"),
                ],
            ),
            _country_panel(),
        ],
    )
