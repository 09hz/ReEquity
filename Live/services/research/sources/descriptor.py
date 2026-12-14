from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, Callable, Protocol

if TYPE_CHECKING:
    # Type-only. A runtime import here is a cycle, not a style choice:
    # services.ai.tool_router.source_policy imports services.research.sources at
    # module top, and importing anything under services.ai also runs
    # services/ai/__init__.py (advisor, LLM provider factory). The router owns
    # the evidence schema; this module only names it.
    from services.ai.tool_router.evidence_schema import EvidencePacket
    from services.research.query_planner import PlannedQuery


LinkBuilder = Callable[..., list[Any]]
RouteBuilder = Callable[[set[str], str], tuple[str, str, bool]]
HintMatcher = Callable[[str, bool], bool]


class EvidenceFetcher(Protocol):
    """Given a planned query, return evidence rather than links to evidence.

    Returns the router's EvidencePacket (services.ai.tool_router.evidence_schema),
    whose rows are EvidenceRow. Not the research-side EvidencePacket in
    services/research/evidence_packet.py -- unifying those is bd ReEquity-hvq.
    """

    def __call__(self, planned: PlannedQuery) -> EvidencePacket: ...


def _default_route(topics: set[str], name: str) -> tuple[str, str, bool]:
    return "low", f"{name} may be useful for broad context.", True


def _no_hint(query: str, has_ticker: bool) -> bool:
    return False


@dataclass(frozen=True)
class SourceDescriptor:
    """One research source.

    link_builder -- given a query, produce search URLs a human can click.
    fetch        -- given a query, return evidence.

    Either may be absent; absence is None, never a stub. A source with neither
    may be registered for identity, policy and diagnostics while its adapter is
    pending (OpenAlex until bd ReEquity-6bk.2), but it may not be offered in
    the selector or selected by default: a user-facing source that can do
    nothing is rejected at construction.
    """

    key: str
    display_name: str
    category: str
    homepage_url: str
    description: str
    ai_use: str
    link_builder: LinkBuilder | None = None
    fetch: EvidenceFetcher | None = None
    aliases: tuple[str, ...] = field(default_factory=tuple)
    requires_key: bool = False
    enabled_by_default: bool = True
    priority: int = 50
    selector_label: str | None = None
    route_name: str | None = None
    selected_by_default: bool = False
    route_builder: RouteBuilder = _default_route
    hint_matcher: HintMatcher = _no_hint
    hint_priority: int = 100
    route_priority: int = 100

    def __post_init__(self) -> None:
        offered = self.enabled_by_default or self.selected_by_default
        if offered and self.link_builder is None and self.fetch is None:
            raise ValueError(
                f"source {self.key!r} is offered to users but has neither a "
                "link_builder nor a fetch, so selecting it does nothing; give it "
                "one, or set enabled_by_default=False and selected_by_default="
                "False until its adapter lands"
            )

    @property
    def can_supply_evidence(self) -> bool:
        return self.fetch is not None
