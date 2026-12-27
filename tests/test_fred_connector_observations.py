"""``fred_connector.fetch_series_observations`` is the series layer (bd ReEquity-ul2).

It used to be a fifth FRED observation fetch path: its own JSON API request,
``sort_order=desc``, raw FRED dicts with the ``"."`` sentinel still in them.
It now delegates to ``services.research.series``, so these tests pin what it
returns after the fold -- and, deliberately, the one behaviour that moved:

``limit`` counts NUMERIC observations. Before the fold it counted raw rows,
placeholders included, so ``limit=24`` on a daily series with a holiday in the
window gave 23 numbers. The series layer has exactly one meaning of ``limit``
(the last n numeric observations) and every other FRED call site already uses
it; a second meaning would be the second implementation AGENTS.md rule 6
forbids. Recorded on bd ReEquity-ul2.

No network: the shared HTTP client's session is replaced.
"""

from __future__ import annotations

from urllib.parse import parse_qs, urlsplit

import pytest
from fake_http import FakeResponse, install_fake_session

from services.research import fred_connector
from services.research.series import clear_series_cache

ROWS = [
    ("2025-12-19", "4.15"),
    ("2025-12-22", "4.17"),
    ("2025-12-23", "4.18"),
    ("2025-12-24", "4.13"),
    ("2025-12-25", "."),
    ("2025-12-26", "4.14"),
    ("2025-12-29", "."),
]


def _csv_only(url: str) -> FakeResponse:
    """Only the series layer's transport answers; the old JSON path is refused."""
    parts = urlsplit(url)
    assert parts.path.endswith("/graph/fredgraph.csv"), f"left the series layer: {url}"
    query = {key: values[-1] for key, values in parse_qs(parts.query).items()}
    start, end = query.get("cosd", ""), query.get("coed", "")
    rows = [r for r in ROWS if (not start or r[0] >= start) and (not end or r[0] <= end)]
    body = "observation_date,DGS10\n" + "".join(f"{d},{v}\n" for d, v in rows)
    return FakeResponse(body)


@pytest.fixture(autouse=True)
def _fresh_series_cache():
    clear_series_cache()
    yield
    clear_series_cache()


def test_observations_come_newest_first_with_no_missing_sentinel(monkeypatch) -> None:
    install_fake_session(monkeypatch, _csv_only)
    rows = fred_connector.fetch_series_observations("dgs10", api_key="k", limit=12)
    assert rows == [
        {"date": "2025-12-26", "value": 4.14},
        {"date": "2025-12-24", "value": 4.13},
        {"date": "2025-12-23", "value": 4.18},
        {"date": "2025-12-22", "value": 4.17},
        {"date": "2025-12-19", "value": 4.15},
    ]


def test_limit_counts_numeric_observations_not_placeholder_rows(monkeypatch) -> None:
    """The deliberate change; see the module docstring."""
    install_fake_session(monkeypatch, _csv_only)
    rows = fred_connector.fetch_series_observations("DGS10", api_key="k", limit=3)
    assert [row["date"] for row in rows] == ["2025-12-26", "2025-12-24", "2025-12-23"]


def test_the_observation_window_reaches_the_series_layer(monkeypatch) -> None:
    calls = install_fake_session(monkeypatch, _csv_only)
    rows = fred_connector.fetch_series_observations(
        "DGS10",
        api_key="k",
        observation_start="2025-12-22",
        observation_end="2025-12-24",
    )
    assert [row["date"] for row in rows] == ["2025-12-24", "2025-12-23", "2025-12-22"]
    assert "cosd=2025-12-22" in calls[0]["url"] and "coed=2025-12-24" in calls[0]["url"]


def test_no_numeric_observations_is_an_empty_list_not_an_error(monkeypatch) -> None:
    """``summarize_fred_series`` reports that as an empty summary, as it always has."""
    install_fake_session(monkeypatch, _csv_only)
    assert (
        fred_connector.fetch_series_observations(
            "DGS10", api_key="k", observation_start="2025-12-29"
        )
        == []
    )


def test_a_missing_key_still_raises_before_any_request(monkeypatch) -> None:
    monkeypatch.delenv("FRED_API_KEY", raising=False)
    calls = install_fake_session(monkeypatch, _csv_only)
    with pytest.raises(RuntimeError, match="FRED_API_KEY is not configured"):
        fred_connector.fetch_series_observations("DGS10")
    assert calls == []
