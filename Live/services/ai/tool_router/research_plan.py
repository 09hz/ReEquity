from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from services.research.sources import all_sources

from .source_policy import classify_source
from .tool_registry import get_tool_registry_diagnostics


@dataclass
class ResearchPlanStep:
    source_family: str
    reason: str
    auto_fetch: bool
    evidence_goal: str
    priority: int = 50
    context_only: bool = False

    def to_dict(self) -> dict[str, Any]:
        return {
            "source_family": self.source_family,
            "reason": self.reason,
            "auto_fetch": self.auto_fetch,
            "evidence_goal": self.evidence_goal,
            "priority": self.priority,
            "context_only": self.context_only,
        }


@dataclass
class ResearchPlan:
    question: str
    steps: list[ResearchPlanStep] = field(default_factory=list)
    third_party_context_allowed: bool = True
    router_mode: str = "experimental_foundation"
    output_mode: str = "evidence_packet_markdown_summary_chart_ready"

    def to_dict(self) -> dict[str, Any]:
        return {
            "question": self.question,
            "router_mode": self.router_mode,
            "output_mode": self.output_mode,
            "third_party_context_allowed": self.third_party_context_allowed,
            "steps": [step.to_dict() for step in self.steps],
        }

    def to_markdown(self) -> str:
        lines = [
            "# AI Research Plan",
            "",
            f"- Router mode: {self.router_mode}",
            f"- Output mode: {self.output_mode}",
            f"- Third-party context allowed: {self.third_party_context_allowed}",
            f"- Question: {self.question}",
            "",
            "## Planned steps",
        ]
        if not self.steps:
            lines.append("- No steps planned.")
        for idx, step in enumerate(sorted(self.steps, key=lambda s: s.priority), start=1):
            mode = "auto-fetch" if step.auto_fetch else "manual/disabled"
            if step.context_only:
                mode += ", context-only"
            lines.append(f"{idx}. {step.source_family} — {mode}")
            lines.append(f"   - Goal: {step.evidence_goal}")
            lines.append(f"   - Reason: {step.reason}")
        return "\n".join(lines)


_TOPIC_TERMS: dict[str, set[str]] = {
    "company": {"amd", "nvidia", "intel", "ticker", "revenue", "eps", "net income", "operating income", "cash", "shares", "10-q", "10-k", "filing", "companyfacts"},
    "inflation": {"cpi", "core cpi", "pce", "core pce", "inflation", "ppi", "price index", "prices"},
    "labor": {"unemployment", "payrolls", "jobs", "wages", "earnings", "labor"},
    "growth": {"gdp", "real gdp", "growth", "recession", "income", "spending", "consumption"},
    "rates": {"fed", "rates", "fed funds", "treasury", "yield", "10y", "2y"},
}
_CONTEXT_TERMS = {"news", "headline", "third-party", "reuters", "bloomberg", "market reaction", "narrative"}


def _contains_any(text: str, words: set[str]) -> bool:
    return any(word in text for word in words)


def _tool_enabled(source_family: str) -> bool:
    diagnostics = get_tool_registry_diagnostics()
    for tool in diagnostics.tools:
        if tool.source_family.lower() == source_family.lower() and tool.enabled:
            return True
    return False


def _official_auto_fetch(source_family: str) -> bool:
    diagnostics = get_tool_registry_diagnostics()
    for tool in diagnostics.tools:
        if tool.source_family.lower() == source_family.lower() and tool.auto_fetch_allowed:
            return True
    return False


def build_research_plan(question: str, third_party_context_allowed: bool = True) -> ResearchPlan:
    q = str(question or "").lower()
    plan = ResearchPlan(question=str(question or ""), third_party_context_allowed=third_party_context_allowed)
    planned: dict[str, ResearchPlanStep] = {}

    def add(source_family: str, reason: str, evidence_goal: str, priority: int, context_only: bool = False) -> None:
        policy = classify_source(source_family)
        auto_fetch = bool(policy.allowed and not context_only and _official_auto_fetch(source_family))
        if context_only:
            auto_fetch = False
        if source_family not in planned or priority < planned[source_family].priority:
            planned[source_family] = ResearchPlanStep(
                source_family=source_family,
                reason=reason,
                auto_fetch=auto_fetch,
                evidence_goal=evidence_goal,
                priority=priority,
                context_only=context_only,
            )

    topics = {topic for topic, terms in _TOPIC_TERMS.items() if _contains_any(q, terms)}
    # Which sources each topic plans is descriptor data (PlanRule), so the plan
    # names every source by its policy label and never keeps a table of its own.
    for source in all_sources():
        for rule in source.plan_rules:
            if rule.topic in topics:
                add(source.policy_label, rule.reason, rule.evidence_goal, rule.priority)

    if third_party_context_allowed and _contains_any(q, _CONTEXT_TERMS):
        add(
            "third_party_news",
            "question asks for current narrative or news context",
            "context-only narrative; cannot override official facts",
            80,
            context_only=True,
        )

    if not planned:
        for source in all_sources():
            for rule in source.plan_rules:
                if rule.topic == "default":
                    add(source.policy_label, rule.reason, rule.evidence_goal, rule.priority)

    plan.steps = sorted(planned.values(), key=lambda step: step.priority)
    return plan
