"""The HTML page Dash serves around the app (bd ReEquity-fmx).

Dash's default index has a bare ``<html>``: no ``lang``, so screen readers
guess the language and the audit flagged it (2026-12-29, L4). This is the
default template with ``lang="en"``; every ``{%...%}`` slot Dash requires is
kept, and Dash validates them when the string is assigned.
"""

from __future__ import annotations

PAGE_LANGUAGE = "en"

INDEX_STRING = f"""<!DOCTYPE html>
<html lang="{PAGE_LANGUAGE}">
    <head>
        {{%metas%}}
        <title>{{%title%}}</title>
        {{%favicon%}}
        {{%css%}}
    </head>
    <body>
        {{%app_entry%}}
        <footer>
            {{%config%}}
            {{%scripts%}}
            {{%renderer%}}
        </footer>
    </body>
</html>
"""
