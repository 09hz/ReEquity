"""A canonical EvidenceRow reaches the Research Analyst's prompt intact.

SourceDescriptor.fetch returns list[EvidenceRow]. The only live consumer of
evidence is ResearchAnalystService.build_prompt, whose packet markdown becomes
the model's context. Before bd ReEquity-hvq step 2c a row handed to that path
was accepted by duck typing but lost its source family, its summary, its date
and its identity: the model saw a bare domain where the source name belonged.
"""
from __future__ import annotations

from services.ai.research_analyst import ResearchAnalystService
from services.research.evidence_row import EvidenceRow

QUESTION = "What is the outlook for inflation persistence?"
ABSTRACT = "We estimate persistence of core inflation across 40 economies."


def _row() -> EvidenceRow:
    return EvidenceRow(
        source_family="OpenAlex",
        source_quality="third_party_context_only",
        evidence_type="scholarly_work",
        title="Inflation persistence in advanced economies",
        url="https://openalex.org/W123",
        tool_name="openalex_search",
        values={"cited_by_count": 42},
        metadata={"abstract": ABSTRACT, "published_at": "2024-03-01"},
        confidence="medium",
        notes=["Context only; not an official statistic."],
    )


def _prompt(rows):
    return ResearchAnalystService().build_prompt(question=QUESTION, raw_items=rows)


def test_the_source_family_names_the_source_in_the_analyst_context():
    prompt = _prompt([_row()])

    assert "OpenAlex" in prompt.context
    assert prompt.packet.items[0].source.publisher == "OpenAlex"


def test_the_row_summary_and_date_reach_the_analyst_context():
    prompt = _prompt([_row()])
    item = prompt.packet.items[0]

    assert item.summary == ABSTRACT
    assert ABSTRACT in prompt.context
    assert item.source.published_at == "2024-03-01"


def test_the_row_keeps_its_identity_and_trust_fields():
    row = _row()
    item = _prompt([row]).packet.items[0]

    assert item.raw == row.to_dict()
    assert item.raw["row_id"] == row.row_id
    assert item.raw["source_quality"] == "third_party_context_only"
    assert item.raw["evidence_type"] == "scholarly_work"


def test_the_row_values_survive():
    item = _prompt([_row()]).packet.items[0]

    assert item.values == {"cited_by_count": 42}


def test_a_minimal_row_still_builds():
    row = EvidenceRow(
        source_family="Fetch Probe",
        source_quality="unknown",
        evidence_type="synthetic",
        title="Bare row",
    )
    item = _prompt([row]).packet.items[0]

    assert item.title == "Bare row"
    assert item.source.publisher == "Fetch Probe"
    assert item.summary == ""
    assert item.raw["row_id"] == row.row_id
