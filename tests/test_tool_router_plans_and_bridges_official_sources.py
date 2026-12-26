"""The AI tool router plans official sources and bridges legacy briefs into rows.

These assertions used to live in two direct-run scripts inside the package,
``services/ai/tool_router/self_test.py`` and ``legacy_bridge_self_test.py``,
which pytest never collected. They moved here unchanged in substance (bd
ReEquity-oqq), so they now run with the suite instead of only by hand.
"""
from __future__ import annotations

import json

from services.ai.tool_router.context_builder import build_evidence_packet
from services.ai.tool_router.legacy_bridge import (
    build_router_packet_from_legacy_brief,
    write_router_packet_diagnostics_from_legacy_brief,
)
from services.ai.tool_router.research_plan import build_research_plan
from services.ai.tool_router.source_policy import classify_source
from services.ai.tool_router.tool_registry import get_tool_registry_diagnostics
from services.research.evidence_row import EvidenceRow


SAMPLE_BRIEF = [
    {
        "title": "ADVANCED MICRO DEVICES INC (AMD) revenue from SEC companyfacts",
        "source": "SEC EDGAR companyfacts",
        "kind": "sec-companyfacts",
        "confidence": "high",
        "url": "https://data.sec.gov/api/xbrl/companyfacts/CIK0000002488.json",
        "ticker": "AMD",
        "entity": "ADVANCED MICRO DEVICES INC",
        "metric": "revenue",
        "latest_value": 10253000000,
        "unit": "USD",
        "period_end": "2026-03-28",
        "filed": "2026-05-06",
        "form": "10-Q",
        "accession": "0000002488-26-000076",
        "concept": "RevenueFromContractWithCustomerExcludingAssessedTax",
        "cik": "2488",
    },
    {
        "title": "CPIAUCSL: Consumer Price Index for All Urban Consumers: All Items in U.S. City Average",
        "source": "FRED",
        "kind": "fred-data",
        "confidence": "high",
        "url": "https://fred.stlouisfed.org/series/CPIAUCSL",
        "summary": "Latest FRED value for CPIAUCSL: 333.979 on 2026-05-01 (Index 1982-1984=100, Monthly). Prior value: 332.407 on 2026-04-01; change vs prior: +1.572.",
    },
    {
        "title": "FRED series: Nonfarm Payrolls (PAYEMS)",
        "source": "FRED",
        "kind": "official-series",
        "confidence": "high",
        "url": "https://fred.stlouisfed.org/series/PAYEMS",
        "summary": "Employment trend context.",
    },
    {
        "title": "All Employees, Total Nonfarm",
        "source": "BLS",
        "kind": "bls-data",
        "confidence": "high",
        "url": "https://data.bls.gov/timeseries/CES0000000001",
        "summary": "Latest BLS value for CES0000000001: 158,984 on 2026-06-01 (Thousands of persons, Monthly). Prior value: 158,927 on 2026-05-01; change vs prior: +57.",
    },
]

OFFICIAL_FAMILIES = {"SEC", "FRED", "BLS", "BEA"}


def test_a_mixed_company_and_macro_question_plans_every_official_family():
    question = "Compare AMD revenue EPS CPI PCE unemployment wages over five years"
    plan = build_research_plan(question, third_party_context_allowed=True)
    assert OFFICIAL_FAMILIES <= {step.source_family for step in plan.steps}


def test_official_data_supplies_numbers_and_wire_news_cannot_override_it():
    assert classify_source("FRED").can_supply_numeric_facts
    assert not classify_source("Reuters").can_override_official


def test_an_official_row_makes_the_packet_chart_ready_with_guardrails():
    question = "Compare AMD revenue EPS CPI PCE unemployment wages over five years"
    plan = build_research_plan(question, third_party_context_allowed=True)
    row = EvidenceRow(
        source_family="FRED",
        source_quality="official_authoritative",
        evidence_type="macro_timeseries",
        title="CPIAUCSL sample row",
        url="https://fred.stlouisfed.org/series/CPIAUCSL",
        confidence="sample",
        values={
            "series_id": "CPIAUCSL",
            "latest_value": 333.979,
            "latest_date": "2026-05-01",
            "unit": "Index 1982-1984=100",
        },
    )
    packet = build_evidence_packet(question, plan=plan, rows=[row])
    assert packet.chart_ready_data
    assert "Official data rows override" in packet.markdown_summary
    assert get_tool_registry_diagnostics().tools


def test_a_legacy_brief_bridges_into_rows_for_every_official_family():
    packet = build_router_packet_from_legacy_brief(
        SAMPLE_BRIEF, question="Compare AMD revenue with CPI and payrolls", include_bea_placeholder=True
    )
    assert OFFICIAL_FAMILIES <= set(packet.rows_by_source())
    assert packet.chart_ready_data

    fred = [row for row in packet.rows if row.source_family == "FRED"]
    assert any(r.values.get("series_id") == "CPIAUCSL" and r.values.get("latest_value") == 333.979 for r in fred)
    bls = [row for row in packet.rows if row.source_family == "BLS"]
    assert any(r.values.get("series_id") == "CES0000000001" and r.values.get("latest_value") == 158984 for r in bls)


def test_the_legacy_bridge_writes_a_status_file_matching_its_packet(tmp_path):
    packet = write_router_packet_diagnostics_from_legacy_brief(
        SAMPLE_BRIEF,
        output_dir=tmp_path,
        question="Compare AMD revenue with CPI and payrolls",
        include_bea_placeholder=True,
    )
    status = json.loads((tmp_path / "router_last_legacy_bridge_status.json").read_text(encoding="utf-8"))
    assert status["row_count"] == len(packet.rows)
