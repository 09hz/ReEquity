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


def test_hydrate_approved_recommendation_uses_the_series_layer(monkeypatch, golden) -> None:
    """The whole hydration path, with the network replaced by a fixture.

    Patched by NAME on the module rather than by the private helper's identity,
    so this test keeps working when the fetch becomes a delegation.
    """
    calls: list[tuple[str, float]] = []

    def _fake_fetch(series_id: str, *, timeout_seconds: float = 10.0):
        calls.append((series_id, timeout_seconds))
        return list(ASCENDING_OBSERVATIONS)

    monkeypatch.setattr(evidence_hydration, "_fred_observation_rows", _fake_fetch, raising=False)
    monkeypatch.setattr(evidence_hydration, "_fetch_fred_csv_observations", _fake_fetch, raising=False)

    item, status = evidence_hydration.hydrate_approved_recommendation(
        RECOMMENDATION, added_at=FIXED_ADDED_AT, sequence=3
    )
    assert status == {"hydrated": True, "discovery_only": False, "series_id": "CPIAUCSL", "error": ""}
    assert calls and calls[0][0] == "CPIAUCSL"
    golden("fred_hydrated_evidence_item_end_to_end", _scrub(item))


@pytest.mark.parametrize("has_observations", [True, False])
def test_structured_gap_fill_item_shape(monkeypatch, golden, has_observations: bool) -> None:
    """gap_fill's evidence dict, for both the loaded and the empty case.

    This is the call site whose observation ORDER changed: it used to ask FRED
    for ``sort_order=desc`` and index ``[0]``/``[1]`` as latest and previous.
    The golden records the SUMMARY TEXT and the metadata's
    latest_observation/previous_observation, which is what a reader of the
    evidence actually sees, so a silent order flip would fail here.
    """
    monkeypatch.setenv("FRED_API_KEY", "test-key-not-a-real-key")
    monkeypatch.delenv("FRED_API_KEY_ID", raising=False)

    descending = list(reversed(ASCENDING_OBSERVATIONS))

    def _fake_desc(series_id: str, *, limit: int = 6, api_key: str = ""):
        return descending[:6] if has_observations else []

    def _fake_asc(series_id: str, *, limit: int = 6, api_key: str = ""):
        return ASCENDING_OBSERVATIONS[-6:] if has_observations else []

    monkeypatch.setattr(research_analyst_gap_fill, "_fetch_fred_observations", _fake_desc, raising=False)
    monkeypatch.setattr(research_analyst_gap_fill, "_fred_observation_rows", _fake_asc, raising=False)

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
