"""The two FRED evidence builders keep producing the same evidence dicts.

bd ReEquity-liz.11 slice A folds three independent FRED observation fetchers
into one ``services.research.series`` layer. The fetchers disagreed on
observation ORDER (gap_fill returned descending, the other two ascending), so
the refactor had to change one call site's internal shape. These goldens pin
what the two evidence-producing call sites emit to their CONSUMERS, which is
the contract that must not move.

Written against the pre-refactor code and committed before the refactor, so a
pass afterwards is evidence and not a regenerated expectation. Nothing here
touches the network: every fetch is stubbed.
"""

from __future__ import annotations

from typing import Any

import pytest

from services.research import evidence_hydration, research_analyst_gap_fill
from services.research.series import clear_series_cache, fred_series


FIXED_ADDED_AT = "2026-01-02T03:04:05+00:00"

# Twelve monthly observations, ascending, so the 1/3/6-period changes in
# _trend_from_ascending_rows are all exercised.
ASCENDING_OBSERVATIONS: list[dict[str, Any]] = [
    {"date": "2025-01-01", "value": 100.0},
    {"date": "2025-02-01", "value": 100.5},
    {"date": "2025-03-01", "value": 101.25},
    {"date": "2025-04-01", "value": 101.0},
    {"date": "2025-05-01", "value": 102.75},
    {"date": "2025-06-01", "value": 103.5},
    {"date": "2025-07-01", "value": 104.0},
    {"date": "2025-08-01", "value": 103.75},
    {"date": "2025-09-01", "value": 105.5},
    {"date": "2025-10-01", "value": 106.25},
    {"date": "2025-11-01", "value": 107.0},
    {"date": "2025-12-01", "value": 108.5},
]

RECOMMENDATION: dict[str, Any] = {
    "id": "rec-cpi-1",
    "rec_id": "rec-cpi-1",
    "title": "FRED CPIAUCSL - Consumer Price Index for All Urban Consumers",
    "source": "fred",
    "kind": "fred-series-recommendation",
    "url": "https://fred.stlouisfed.org/series/CPIAUCSL",
    "bucket": "macro",
    "summary": "CPI headline index.",
    "metadata": {"series_id": "CPIAUCSL", "origin": "newsroom-queue"},
}


def _scrub(value: Any) -> Any:
    """Replace wall-clock fields so the golden is about SHAPE, not when it ran."""
    if isinstance(value, dict):
        return {key: ("<timestamp>" if key in _TIME_KEYS else _scrub(item)) for key, item in value.items()}
    if isinstance(value, list):
        return [_scrub(item) for item in value]
    return value


_TIME_KEYS = frozenset({"fetched_at", "hydrated_at", "approved_at", "generated_at"})


def test_hydrated_fred_evidence_item_shape(golden) -> None:
    item = evidence_hydration.build_hydrated_fred_evidence_item(
        RECOMMENDATION,
        observations=list(ASCENDING_OBSERVATIONS),
        added_at=FIXED_ADDED_AT,
        sequence=3,
    )
    golden("fred_hydrated_evidence_item", _scrub(item))


def _graph_csv(series_id: str, observations: list[dict[str, Any]]) -> str:
    lines = [f"observation_date,{series_id}"]
    lines += [f"{row['date']},{row['value']}" for row in observations]
    return "\n".join(lines) + "\n"


@pytest.fixture
def fred_csv(monkeypatch):
    """Stub the ONE HTTP seam in the series layer and bypass its cache.

    Patching ``_read_url`` rather than a per-module private fetcher means these
    tests exercise the real delegation, the real CSV parsing and the real
    ascending sort -- everything but the socket.
    """
    requested: list[str] = []

    def _install(series_id: str, observations: list[dict[str, Any]]) -> list[str]:
        payload = _graph_csv(series_id, observations)

        def _fake_read(url: str, *, accept: str, timeout_seconds: float) -> str:
            requested.append(url)
            assert "fredgraph.csv" in url, f"series layer left the CSV transport: {url}"
            return payload

        monkeypatch.setattr(fred_series, "_read_url", _fake_read)
        monkeypatch.setattr(fred_series, "DEFAULT_CACHE_TTL_SECONDS", 0)
        clear_series_cache()
        return requested

    return _install


def test_hydrate_approved_recommendation_uses_the_series_layer(fred_csv, golden) -> None:
    """The whole hydration path, with the socket replaced by a fixture."""
    requested = fred_csv("CPIAUCSL", ASCENDING_OBSERVATIONS)

    item, status = evidence_hydration.hydrate_approved_recommendation(
        RECOMMENDATION, added_at=FIXED_ADDED_AT, sequence=3
    )
    assert requested, "hydration did not reach the series layer at all"
    assert status == {"hydrated": True, "discovery_only": False, "series_id": "CPIAUCSL", "error": ""}
    golden("fred_hydrated_evidence_item_end_to_end", _scrub(item))


@pytest.mark.parametrize("has_observations", [True, False])
def test_structured_gap_fill_item_shape(monkeypatch, fred_csv, golden, has_observations: bool) -> None:
    """gap_fill's evidence dict, for both the loaded and the empty case.

    This is the call site whose observation ORDER changed: it used to ask FRED
    for ``sort_order=desc`` and index ``[0]``/``[1]`` as latest and previous.
    The golden records the SUMMARY TEXT and the metadata's
    latest_observation/previous_observation, which is what a reader of the
    evidence actually sees, so a silent order flip would fail here.
    """
    monkeypatch.setenv("FRED_API_KEY", "test-key-not-a-real-key")
    monkeypatch.delenv("FRED_API_KEY_ID", raising=False)

    fred_csv("CPIAUCSL", ASCENDING_OBSERVATIONS if has_observations else [])

    items, plan, error = research_analyst_gap_fill.build_structured_gap_fill_items(
        question="What is headline inflation doing?",
        topic="inflation",
        max_items=2,
    )
    assert items, "gap-fill produced no items"
    suffix = "loaded" if has_observations else "empty"
    golden(f"fred_structured_gap_fill_item_{suffix}", _scrub(items[0]))
    assert isinstance(plan, dict)
    if has_observations:
        assert error is None or "FRED_API_KEY" not in error
