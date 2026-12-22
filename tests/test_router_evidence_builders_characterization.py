"""Characterization tests for the public router-side evidence builders.

Row IDs, fetched timestamps, packet IDs, and packet timestamps are generated
at construction time.  Each snapshot neutralizes those fields in the in-memory
objects before serialization so wall-clock UUID/time drift cannot replace a
real behaviour change.
"""
from __future__ import annotations

from typing import Any

import pytest

from services.ai.tool_router.context_builder import (
    build_chart_ready_data,
    build_evidence_packet,
    build_markdown_summary,
    rows_from_legacy_newsroom_items,
)
from services.ai.tool_router.router_diagnostics_packet import RouterDiagnosticsPacket
from services.research.evidence_row import EvidenceRow
from services.ai.tool_router.legacy_bridge import (
    build_router_packet_from_legacy_brief,
    legacy_brief_to_evidence_rows,
    legacy_newsroom_item_to_evidence_row,
    make_bea_placeholder_row,
)
from services.ai.tool_router.research_plan import build_research_plan

pytestmark = pytest.mark.characterization

FIXED_ROW_ID = "evidence-fixed"
FIXED_FETCHED_AT = "2026-01-02T14:30:00+00:00"
FIXED_PACKET_ID = "packet-fixed"
FIXED_CREATED_AT = "2026-01-02T14:31:00+00:00"


def _neutralize_packet(packet: RouterDiagnosticsPacket) -> dict[str, Any]:
    packet.packet_id = FIXED_PACKET_ID
    packet.created_at = FIXED_CREATED_AT
    for index, row in enumerate(packet.rows, start=1):
        row.row_id = f"{FIXED_ROW_ID}-{index}"
        row.fetched_at = FIXED_FETCHED_AT
    for index, chart_row in enumerate(packet.chart_ready_data, start=1):
        chart_row["row_id"] = f"{FIXED_ROW_ID}-{index}"
    return packet.to_dict()


def _neutralize_row(row: EvidenceRow, index: int = 1) -> dict[str, Any]:
    row.row_id = f"{FIXED_ROW_ID}-{index}"
    row.fetched_at = FIXED_FETCHED_AT
    return row.to_dict()


def test_empty_router_builders(golden):
    empty_packet = build_evidence_packet(" ")
    golden("router_evidence_empty_builders", {
        "chart_ready": build_chart_ready_data([]),
        "markdown": build_markdown_summary(empty_packet),
        "packet": _neutralize_packet(empty_packet),
        "legacy_newsroom": rows_from_legacy_newsroom_items([]),
        "legacy_bridge": [
            _neutralize_row(row, index)
            for index, row in enumerate(
                legacy_brief_to_evidence_rows([]),
                start=1,
            )
        ],
        "bea_placeholder": _neutralize_row(make_bea_placeholder_row()),
    })


def test_chart_ready_data_resolves_aliases_preserves_order_and_drops_missing(golden):
    rows = [
        EvidenceRow(
            source_family="FRED",
            source_quality="official_authoritative",
            evidence_type="macro_timeseries",
            title="GDP",
            url="https://fred.stlouisfed.org/series/GDP",
            row_id="first",
            fetched_at="2026-01-01T00:00:00+00:00",
            values={
                "latest_date": "2026-01-01",
                "latest_value": 1234.56789,
                "series_id": "GDP",
                "unit": "Percent",
            },
        ),
        EvidenceRow(
            source_family="Reuters",
            source_quality="third_party_context_only",
            evidence_type="news",
            title="Fallback title",
            values={
                "date": "2025-12-31",
                "value": 42,
                "metric": "revenue",
                "units": "USD",
            },
        ),
        EvidenceRow(
            source_family="BLS",
            source_quality="official_authoritative",
            evidence_type="macro_timeseries",
            title="Missing values",
            values={"latest_date": "2026-01-01"},
        ),
        EvidenceRow(
            source_family="SEC",
            source_quality="official_authoritative",
            evidence_type="sec_companyfacts",
            title="Missing date",
            values={"latest_value": 9},
        ),
    ]
    for index, row in enumerate(rows, start=1):
        row.row_id = f"{FIXED_ROW_ID}-{index}"
        row.fetched_at = FIXED_FETCHED_AT
    golden("router_evidence_chart_ready_data", build_chart_ready_data(rows))


def test_markdown_summary_pins_source_and_quality_sorting(golden):
    rows = [
        EvidenceRow("Reuters", "third_party_context_only", "news", "Reuters row"),
        EvidenceRow("FRED", "official_authoritative", "macro_timeseries", "FRED first"),
        EvidenceRow("BLS", "official_authoritative", "macro_timeseries", "BLS row"),
        EvidenceRow("FRED", "official_authoritative", "macro_timeseries", "FRED second"),
        EvidenceRow("unknown_blog", "blocked_or_low_trust", "news", "Blocked row"),
    ]
    packet = build_evidence_packet("Compare sources", rows=rows)
    _neutralize_packet(packet)
    golden("router_evidence_markdown_summary", {
        "markdown": build_markdown_summary(packet),
        "packet_markdown": packet.to_markdown(),
    })


def test_evidence_packet_composes_plan_rows_chart_and_markdown(golden):
    plan = build_research_plan("inflation and CPI")
    rows = [
        EvidenceRow(
            "FRED",
            "official_authoritative",
            "macro_timeseries",
            "CPI series",
            url="https://fred.stlouisfed.org/series/CPIAUCSL",
            values={
                "series_id": "CPIAUCSL",
                "latest_value": 321.2,
                "latest_date": "2025-12-01",
                "unit": "Index",
            },
            metadata={"release": "Monthly"},
            confidence="high",
        ),
        EvidenceRow(
            "Reuters",
            "third_party_context_only",
            "news",
            "Inflation narrative",
            url="https://reuters.com/world/inflation",
            confidence="medium",
        ),
    ]
    packet = build_evidence_packet("How is inflation moving?", plan=plan, rows=rows)
    golden("router_evidence_packet_composition", _neutralize_packet(packet))


def test_legacy_newsroom_conversion_defaults_and_value_metadata_routing(golden):
    items = [
        {},
        {
            "headline": "BLS headline",
            "link": "https://www.bls.gov/cpi/",
            "type": "bls-data",
            "validity": "high",
            "latest_value": "314.1",
            "latest_date": "2025-11-01",
            "units": "Index",
            "extra": {"nested": "metadata"},
        },
        "not-a-dict",
        {
            "source": "FRED",
            "title": "Fed series",
            "url": "https://fred.stlouisfed.org/series/GDP",
            "kind": "fred-data",
            "confidence": "medium",
            "series_id": "GDP",
            "metric": "Gross Domestic Product",
            "value": 30123.4,
            "period_end": "2025-09-30",
        },
    ]
    rows = rows_from_legacy_newsroom_items(items)
    golden("router_evidence_legacy_newsroom_conversion", [
        _neutralize_row(row, index)
        for index, row in enumerate(rows, start=1)
    ])


def test_legacy_bridge_catalog_sources_bea_placeholder_and_error_fallback(golden):
    class ThrowingDict(dict):
        def get(self, key, default=None):
            if key == "source":
                raise RuntimeError("public conversion source lookup failed")
            return super().get(key, default)

    brief = [
        {
            "source": "FRED",
            "summary": "Latest FRED value for GDP: $30,123.4 on 2025-09-30. (Billions of dollars, Quarterly). Prior value: $29,800.1 on 2025-06-30.",
            "title": "GDP release",
            "url": "https://fred.stlouisfed.org/series/GDP",
            "kind": "fred-data",
            "confidence": "high",
        },
        {
            "source": "SEC",
            "ticker": "AAPL",
            "entity": "Apple Inc",
            "metric": "Revenues",
            "latest_value": "$123,456",
            "unit": "USD",
            "period_end": "2025-09-30",
            "filed": "2025-10-31",
            "form": "10-K",
            "accession": "0000320193-25-000001",
            "concept": "RevenueFromContractWithCustomer",
        },
        {
            "source": "Reuters",
            "kind": "news",
            "headline": "Market reaction",
            "link": "https://reuters.com/world/market",
            "validity": "medium",
        },
        {},
        ThrowingDict({"title": "This dict will fail"}),
        "not-a-dict",
    ]

    direct_row = legacy_newsroom_item_to_evidence_row(
        {
            "source": "BLS",
            "title": "CPI",
            "summary": "Latest BLS value for CPIAUCSL: 321.2 on 2025-12-01. (Index, Monthly). Prior value: 320.1 on 2025-11-01.",
        },
        index=7,
    )
    packet = build_router_packet_from_legacy_brief(
        brief,
        question="Catalog bridge evidence",
        include_bea_placeholder=True,
    )
    golden("router_evidence_legacy_bridge_catalogs", {
        "direct_bls_row": _neutralize_row(direct_row, 1),
        "packet": _neutralize_packet(packet),
        "bea_placeholder": _neutralize_row(make_bea_placeholder_row("custom reason"), 1),
    })
