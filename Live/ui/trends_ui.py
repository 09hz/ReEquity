"""Layout of the Economic Trends screen.

Reuses the Newsroom panel classes; the screen adds no CSS of its own.
"""

from __future__ import annotations

from dash import dcc, html

from services.research.trends.callbacks import build_trend_figure, option_value
from services.research.trends.explorer import TRANSFORMS
from services.research.trends.registry import chartable_sources, choices_for

_TRANSFORM_LABELS = {
    "level": "Level",
    "change": "Change from prior period",
    "pct_change": "Percent change from prior period",
    "yoy": "Percent change from year ago",
    "rolling_mean": "Rolling mean",
    "index_to_100": "Index to 100",
}


def _series_options() -> list[dict[str, str]]:
    return [
        {
            "label": f"{source.selector_label or source.display_name} · {choice.group} · {choice.label}",
            "value": option_value(source.key, choice.series_id),
        }
        for source in chartable_sources()
        for choice in choices_for(source.key)
    ]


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
            html.Div(
                className="newsroom-panel",
                children=[
                    html.Label("Series", className="newsroom-label"),
                    dcc.Dropdown(
                        id="trends-series",
                        options=_series_options(),
                        value=[],
                        multi=True,
                        className="textColor",
                        placeholder="Pick one or more series",
                    ),
                    html.Label("Transform", className="newsroom-label"),
                    dcc.Dropdown(
                        id="trends-transform",
                        options=[{"label": _TRANSFORM_LABELS[name], "value": name} for name in TRANSFORMS],
                        value="level",
                        clearable=False,
                        searchable=False,
                        className="textColor",
                    ),
                    html.Label("Rolling mean window (observations)", className="newsroom-label"),
                    dcc.Input(
                        id="trends-window", type="number", min=1, step=1, value=3,
                        className="newsroom-input",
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
                                     style={"color": "var(--negative)"}),
                            html.Div(id="trends-notes", className="newsroom-status",
                                     style={"color": "var(--warning)"}),
                            dcc.Graph(id="trends-chart", figure=build_trend_figure()),
                            html.Div(id="trends-series-list"),
                        ]
                    ),
                ],
            ),
        ],
    )
