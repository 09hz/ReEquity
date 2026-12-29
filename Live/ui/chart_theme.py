"""The one Plotly theme for every chart in the app (bd ReEquity-fmx).

Before this each figure builder picked its own colours: the Markets and Watch
charts a navy #0d1b4f, the Strategy Lab charts #10101a/#0a0a12, the candlestick
helper pure black, Economic Trends the stylesheet's #08080b. On the near-black
app the navy plots read as a different product (audit 2026-12-29, M7).

The colours here are the stylesheet's tokens (Live/assets/style.workstation.css
:root), so a chart sits on its card like any other panel. ``install_chart_theme``
registers the template and makes it Plotly's default; figure builders set no
background, font or grid colours of their own, so this module is the only
place a chart's look is decided. Live/app.py installs it once at startup.
"""

from __future__ import annotations

import plotly.graph_objects as go
import plotly.io as pio
from dash import html

TEMPLATE_NAME = "reequity"

#: Stylesheet tokens the template uses, by token name.
TOKENS = {
    "--surface": "#111827",
    "--surface-2": "#1f2937",
    "--ink": "#e5e7eb",
    "--muted-strong": "#d1d5db",
    "--line": "#374151",
    "--line-strong": "#6b7280",
    # Signed-series colours (bd ReEquity-3d0.8). A line or marker is a
    # graphical object, so the 3:1 fill values are right for it; a chart
    # ANNOTATION is text and uses the -text shade.
    "--positive": "#059669",
    "--positive-text": "#34d399",
    "--negative": "#dc2626",
    "--negative-text": "#fca5a5",
    "--accent": "#f59e0b",
    "--info": "#2563eb",
    "--info-text": "#60a5fa",
}
SANS = '"Bahnschrift", "Aptos", "Segoe UI", sans-serif'
MONO = '"Cascadia Mono", "Consolas", "Courier New", monospace'

#: Colour of a signed series, by sign. A line or marker is a graphical object
#: (3:1), so these are the lighter steps: a #059669 line on #111827 reads as a
#: smudge next to a #34D399 one.
SIGNED_LINE = {True: TOKENS["--positive-text"], False: TOKENS["--negative-text"]}

#: The price/zero reference line drawn over a series.
REFERENCE_LINE = TOKENS["--muted-strong"]

#: Fixed hue order for multi-series charts (Economic Trends compares up to
#: eight). It starts with the palette's own blue, gold, green and red steps and
#: continues with four further hues at the same lightness, so every line clears
#: 3:1 on --surface and no two neighbours are a red/green pair. Never cycled:
#: its length is what caps the number of comparable series.
SERIES_COLORS = (
    TOKENS["--info-text"],
    TOKENS["--accent"],
    TOKENS["--positive-text"],
    "#f87171",
    "#a78bfa",
    "#22d3ee",
    "#e879f9",
    "#a3e635",
)


def build_chart_template() -> go.layout.Template:
    """plotly_dark's trace defaults, with the app's own surface, ink and lines."""
    surface, ink, line = TOKENS["--surface"], TOKENS["--ink"], TOKENS["--line"]
    axis = {
        "gridcolor": line,
        "linecolor": TOKENS["--line-strong"],
        "zerolinecolor": TOKENS["--line-strong"],
        "tickcolor": TOKENS["--line-strong"],
    }
    template = go.layout.Template(pio.templates["plotly_dark"])
    template.layout.update(
        paper_bgcolor=surface,
        plot_bgcolor=surface,
        font={"color": ink, "family": SANS},
        title={"font": {"color": ink}},
        xaxis=axis,
        yaxis=axis,
        legend={"bgcolor": "rgba(0,0,0,0)"},
        hoverlabel={
            "bgcolor": TOKENS["--surface-2"],
            "bordercolor": TOKENS["--line-strong"],
            "font": {"color": ink, "family": SANS},
        },
        # Transparent bar, muted icons, ink for the active tool. The white
        # block on the active button was the stylesheet's generic .active
        # rule, excluded there for .modebar-btn.
        modebar={"bgcolor": "rgba(0,0,0,0)", "color": TOKENS["--muted-strong"], "activecolor": ink},
        colorway=list(SERIES_COLORS),
    )
    # Figures are numbers: a monospaced, tabular axis keeps the digits in
    # column as a chart pans (bd ReEquity-3d0.8).
    template.layout.xaxis.tickfont = {"family": MONO}
    template.layout.yaxis.tickfont = {"family": MONO}
    template.layout.hoverlabel.font.family = MONO
    return template


#: Class of the one empty-panel message; styled in style.workstation.css.
EMPTY_STATE_CLASS = "empty-state"


def empty_figure(message: str, *, title: str | None = None, height: int | None = None) -> go.Figure:
    """The one figure for "nothing to plot" (bd ReEquity-8j5).

    The message sits in the middle of the plot and the axes are hidden, so an
    empty load reads as a statement instead of a bare -1..6 grid. Colours come
    from the template, like every other figure. Say what is empty and why
    ("No candles returned for MSFT (1D)"), not "Loading...": a figure built
    here is a finished result, not a placeholder.
    """
    figure = go.Figure()
    figure.update_layout(
        title=title,
        xaxis={"visible": False},
        yaxis={"visible": False},
        showlegend=False,
        annotations=[
            {
                "text": message,
                "xref": "paper",
                "yref": "paper",
                "x": 0.5,
                "y": 0.5,
                "showarrow": False,
                "font": {"size": 15, "color": TOKENS["--muted-strong"]},
            }
        ],
    )
    if height is not None:
        figure.update_layout(height=height)
    return figure


def empty_panel_message(text: str):
    """The one "nothing here yet" line for a list or panel (bd ReEquity-8j5)."""
    return html.Div(text, className=EMPTY_STATE_CLASS)


def install_chart_theme() -> str:
    """Register the template and make it the default for every new figure."""
    pio.templates[TEMPLATE_NAME] = build_chart_template()
    pio.templates.default = TEMPLATE_NAME
    return TEMPLATE_NAME
