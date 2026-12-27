"""``build_fred_research_brief`` keeps producing the same brief (bd ReEquity-ul2).

The brief is what the Newsroom's FRED items are built from. Its observations
used to come from ``fred_connector.fetch_series_observations``, a fifth FRED
observation fetch path with its own transport (the JSON API, newest-first,
raw dicts with FRED's ``"."`` missing sentinel). bd ReEquity-ul2 folds that
path into ``services.research.series``, whose transport is fredgraph.csv and
whose order is ascending -- so the shape between the two changed, and this
golden pins what reaches the brief's CONSUMERS, which must not.

Written against the pre-refactor code and committed in the same change before
the refactor touched anything, so a pass afterwards is evidence and not a
regenerated expectation.

No network. The shared HTTP client's session is replaced by a fake FRED that
serves ONE dataset per series through every transport either implementation
might use -- the JSON observations endpoint (honouring ``sort_order``,
``limit``, ``observation_start``/``observation_end``), fredgraph.csv
(honouring ``cosd``/``coed``) and the JSON metadata endpoint. The test
therefore pins behaviour, not which URL was called.

Every history here is shorter than ``observation_limit``. Whether that limit
counts placeholder rows is the one thing the fold deliberately changed; it is
pinned separately, as a decision, in ``tests/test_fred_connector_observations.py``.
"""

from __future__ import annotations

import json
from typing import Any
from urllib.parse import parse_qs, urlsplit

import pytest
from fake_http import FakeResponse, install_fake_session

from services.research import fred_connector
from services.research.series import clear_series_cache

QUERY = "treasury yields"

#: One dataset per series, ascending, with FRED's "." for a missing print.
DATASETS: dict[str, list[tuple[str, str]]] = {
    # Monthly, every print present.
    "FEDFUNDS": [
        ("2025-05-01", "4.33"),
        ("2025-06-01", "4.33"),
        ("2025-07-01", "4.33"),
        ("2025-08-01", "4.33"),
        ("2025-09-01", "4.22"),
        ("2025-10-01", "4.09"),
        ("2025-11-01", "3.88"),
    ],
    # Daily, and the most recent published row is the "." sentinel: latest
    # must be the newest NUMERIC row, not the placeholder.
    "DGS2": [
        ("2025-12-22", "3.51"),
        ("2025-12-23", "3.53"),
        ("2025-12-24", "3.50"),
        ("2025-12-25", "."),
        ("2025-12-26", "3.47"),
        ("2025-12-29", "3.45"),
        ("2025-12-30", "."),
    ],
    # Daily, placeholder between latest and previous: previous skips it.
    "DGS10": [
        ("2025-12-19", "4.15"),
        ("2025-12-22", "4.17"),
        ("2025-12-23", "4.18"),
        ("2025-12-24", "4.13"),
        ("2025-12-25", "."),
        ("2025-12-26", "4.14"),
    ],
    # Nothing numeric at all: an empty summary, not an error.
    "T10Y2Y": [
        ("2025-12-24", "."),
        ("2025-12-25", "."),
    ],
}

METADATA: dict[str, dict[str, str]] = {
    "FEDFUNDS": {
        "title": "Federal Funds Effective Rate",
        "units": "Percent",
        "frequency": "Monthly",
        "frequency_short": "M",
        "seasonal_adjustment": "Not Seasonally Adjusted",
    },
    "DGS2": {
        "title": "Market Yield on U.S. Treasury Securities at 2-Year Constant Maturity",
        "units": "Percent",
        "frequency": "Daily",
        "frequency_short": "D",
        "seasonal_adjustment": "Not Seasonally Adjusted",
    },
    "DGS10": {
        "title": "Market Yield on U.S. Treasury Securities at 10-Year Constant Maturity",
        "units": "Percent",
        "frequency": "Daily",
        "frequency_short": "D",
        "seasonal_adjustment": "Not Seasonally Adjusted",
    },
    "T10Y2Y": {
        "title": "10-Year Treasury Constant Maturity Minus 2-Year Treasury Constant Maturity",
        "units": "Percent",
        "frequency": "Daily",
        "frequency_short": "D",
        "seasonal_adjustment": "Not Seasonally Adjusted",
    },
}


def _window(rows: list[tuple[str, str]], start: str, end: str) -> list[tuple[str, str]]:
    return [row for row in rows if (not start or row[0] >= start) and (not end or row[0] <= end)]


def fake_fred(url: str) -> FakeResponse:
    """A FRED that answers every transport from the same ``DATASETS``."""
    parts = urlsplit(url)
    query = {key: values[-1] for key, values in parse_qs(parts.query).items()}

    if parts.path.endswith("/graph/fredgraph.csv"):
        series_id = query["id"]
        rows = _window(DATASETS[series_id], query.get("cosd", ""), query.get("coed", ""))
        lines = [f"observation_date,{series_id}"] + [f"{date},{value}" for date, value in rows]
        return FakeResponse("\n".join(lines) + "\n")

    if parts.path.endswith("/fred/series/observations"):
        series_id = query["series_id"]
        rows = _window(
            DATASETS[series_id],
            query.get("observation_start", ""),
            query.get("observation_end", ""),
        )
        if query.get("sort_order") == "desc":
            rows = list(reversed(rows))
        if "limit" in query:
            rows = rows[: int(query["limit"])]
        observations = [
            {"realtime_start": "2025-12-31", "realtime_end": "2025-12-31", "date": d, "value": v}
            for d, v in rows
        ]
        return FakeResponse(json.dumps({"observations": observations}))

    if parts.path.endswith("/fred/series"):
        series_id = query["series_id"]
        return FakeResponse(json.dumps({"seriess": [{"id": series_id, **METADATA[series_id]}]}))

    raise AssertionError(f"the brief asked FRED for something unexpected: {url}")


_TIME_KEYS = frozenset({"generated_at", "fetched_at"})


def _scrub(value: Any) -> Any:
    """Wall-clock fields out, so the golden is about content, not when it ran."""
    if isinstance(value, dict):
        return {
            key: ("<timestamp>" if key in _TIME_KEYS else _scrub(item))
            for key, item in value.items()
        }
    if isinstance(value, list):
        return [_scrub(item) for item in value]
    return value


@pytest.fixture(autouse=True)
def _fresh_series_cache():
    clear_series_cache()
    yield
    clear_series_cache()


def test_the_brief_with_a_key_is_unchanged(monkeypatch, golden) -> None:
    calls = install_fake_session(monkeypatch, fake_fred)

    brief = fred_connector.build_fred_research_brief(QUERY, api_key="test-key-not-a-real-key")

    assert calls, "the brief never reached the (fake) HTTP layer"
    assert [s["series_id"] for s in brief["series_summaries"]] == [
        "FEDFUNDS",
        "DGS2",
        "DGS10",
        "T10Y2Y",
    ]
    golden("fred_research_brief_with_key", _scrub(brief))


def test_the_brief_markdown_with_a_key_is_unchanged(monkeypatch, golden) -> None:
    install_fake_session(monkeypatch, fake_fred)

    brief = fred_connector.build_fred_research_brief(QUERY, api_key="test-key-not-a-real-key")
    brief["generated_at"] = "<timestamp>"

    golden("fred_research_brief_markdown", fred_connector.format_fred_brief_markdown(brief))


def test_the_brief_without_a_key_makes_no_request(monkeypatch, golden) -> None:
    monkeypatch.delenv("FRED_API_KEY", raising=False)
    calls = install_fake_session(monkeypatch, fake_fred)

    brief = fred_connector.build_fred_research_brief(QUERY)

    assert calls == []
    golden("fred_research_brief_without_key", _scrub(brief))
