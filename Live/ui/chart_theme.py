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

TEMPLATE_NAME = "reequity"

#: Stylesheet tokens the template uses, by token name.
TOKENS = {
    "--surface": "#08080b",
    "--surface-2": "#151515",
    "--ink": "#f4f4f4",
    "--muted-strong": "#b8b8b8",
    "--line": "#343434",
    "--line-strong": "#666666",
}
SANS = '"Bahnschrift", "Aptos", "Segoe UI", sans-serif'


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
    )
    return template


def install_chart_theme() -> str:
    """Register the template and make it the default for every new figure."""
    pio.templates[TEMPLATE_NAME] = build_chart_template()
    pio.templates.default = TEMPLATE_NAME
    return TEMPLATE_NAME
