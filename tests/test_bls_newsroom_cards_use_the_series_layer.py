"""The BLS Newsroom cards are built from the one BLS series path.

bd ReEquity-liz.11 slice B. ``bls_newsroom_adapter`` used to post to
api.bls.gov itself, sort the rows itself and decide for itself which row was
"latest" by indexing ``[0]`` of a reverse sort -- the same split-brain that
made slice A necessary for FRED, where one module read ``[0]`` as newest and
another read ``[-1]``.

These tests pin the fold-in BEHAVIOURALLY rather than by source text: the
source-text half lives in ``test_one_economic_series_fetch_path.py``. Offline
throughout; the stub is on ``transport.read_url`` by way of the series module,
so the adapter is exercised through the real series layer rather than against a
fake series layer that could drift from it.
"""

from __future__ import annotations

import json
from typing import Any

import pytest

from services.research import bls_newsroom_adapter
from services.research.series import bls_series, clear_bls_cache


def _series(series_id: str, rows: list[tuple[str, str, str]]) -> dict[str, Any]:
    """Newest-first, the way BLS really answers."""
    return {
        "seriesID": series_id,
        "data": [
            {"year": year, "period": period, "periodName": "", "value": value}
            for year, period, value in rows
        ],
    }


BODY = json.dumps(
    {
        "status": "REQUEST_SUCCEEDED",
        "Results": {
            "series": [
                _series(
                    "CUSR0000SA0",
                    [("2025", "M03", "322.0"), ("2025", "M02", "321.0"), ("2025", "M01", "320.0")],
                ),
                _series(
                    "CUSR0000SA0L1E",
                    [("2025", "M03", "310.0"), ("2025", "M02", "309.0")],
                ),
            ]
        },
    }
)


@pytest.fixture(autouse=True)
def _offline(monkeypatch):
    calls: list[dict[str, Any]] = []

    def _fake_read(url, *, accept, timeout_seconds=12.0, data=None, content_type=""):
        calls.append({"url": url, "data": json.loads(data.decode("utf-8")) if data else None})
        return BODY

    monkeypatch.setattr(bls_series, "read_url", _fake_read)
    clear_bls_cache()
    yield calls
    clear_bls_cache()


def test_the_latest_card_value_is_the_last_ascending_observation(_offline) -> None:
    """Not ``[0]`` of a local reverse sort. The model guarantees the order."""
    items = bls_newsroom_adapter.build_bls_newsroom_items("cpi inflation")
    card = next(item for item in items if item["series_id"] == "CUSR0000SA0")

    assert card["latest_value"] == 322.0
    assert card["latest_date"] == "2025-03-01"
    assert card["previous_value"] == 321.0
    assert card["previous_date"] == "2025-02-01"
    assert card["change"] == pytest.approx(1.0)


def test_every_card_in_a_set_costs_one_request(_offline) -> None:
    """Keyless BLS allows ~25 requests a DAY; a card set must cost one."""
    bls_newsroom_adapter.build_bls_newsroom_items("cpi inflation")
    assert len(_offline) == 1
    assert _offline[0]["data"]["seriesid"] == ["CUSR0000SA0", "CUSR0000SA0L1E"]


def test_the_cards_keep_their_shape(_offline) -> None:
    """The Newsroom reads these keys; folding the fetch in must not move them."""
    items = bls_newsroom_adapter.build_bls_newsroom_items("cpi inflation")
    card = items[0]
    for key in (
        "id",
        "brief_selection_id",
        "brief_dedupe_key",
        "title",
        "summary",
        "url",
        "source",
        "kind",
        "confidence",
        "source_type",
        "selectable",
        "evidence_status",
        "metadata",
    ):
        assert key in card, key
    assert card["source"] == "BLS"
    assert card["kind"] == "bls-data"
    assert card["url"] == "https://data.bls.gov/timeseries/CUSR0000SA0"
    assert card["brief_dedupe_key"] == "bls:CUSR0000SA0:2025-03-01"


def test_a_series_bls_had_nothing_for_still_gets_a_warning_card(monkeypatch) -> None:
    """Dropping it would be indistinguishable from never asking."""
    body = json.dumps(
        {
            "status": "REQUEST_SUCCEEDED",
            "Results": {
                "series": [
                    _series("CUSR0000SA0", [("2025", "M02", "321.0"), ("2025", "M01", "320.0")]),
                    {"seriesID": "CUSR0000SA0L1E", "data": []},
                ]
            },
        }
    )
    monkeypatch.setattr(
        bls_series,
        "read_url",
        lambda url, *, accept, timeout_seconds=12.0, data=None, content_type="": body,
    )
    clear_bls_cache()
    items = bls_newsroom_adapter.build_bls_newsroom_items("cpi inflation")

    kinds = {item["series_id"]: item["kind"] for item in items}
    assert kinds["CUSR0000SA0"] == "bls-data"
    assert kinds["CUSR0000SA0L1E"] == "bls-data-warning"
    blank = next(item for item in items if item["series_id"] == "CUSR0000SA0L1E")
    assert blank["latest_value"] is None
    assert blank["evidence_status"] == "blank or incomplete BLS row"


def test_a_failed_request_degrades_to_one_error_card(monkeypatch) -> None:
    """A spent keyless quota must not take the whole Newsroom result down."""
    quota_spent = (
        '{"status":"REQUEST_NOT_PROCESSED","message":["Request could not be serviced, as the '
        'daily threshold for total number of requests allocated to the user with registration '
        'key  has been reached."],"Results":{}}'
    )
    monkeypatch.setattr(
        bls_series,
        "read_url",
        lambda url, *, accept, timeout_seconds=12.0, data=None, content_type="": quota_spent,
    )
    clear_bls_cache()
    existing = [{"id": "other", "title": "Something else"}]
    results = bls_newsroom_adapter.extend_results_with_bls("cpi", ["bls"], existing)

    assert results[0]["id"] == "bls-data-error"
    assert "daily threshold" in results[0]["summary"]
    assert results[-1]["id"] == "other", "the other results must survive"


def test_an_unrelated_topic_asks_bls_for_nothing(_offline) -> None:
    results = bls_newsroom_adapter.extend_results_with_bls("tesla delivery numbers", ["sec"], [])
    assert results == []
    assert _offline == [], "no request may be sent for a topic BLS cannot answer"


def test_the_series_registry_has_one_home() -> None:
    """``BLS_SERIES`` here IS the series layer's registry, not a copy of it."""
    assert bls_newsroom_adapter.BLS_SERIES is bls_series.KNOWN_SERIES
