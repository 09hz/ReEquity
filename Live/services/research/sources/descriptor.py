from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, Callable, Protocol

if TYPE_CHECKING:
    from services.research.query_planner import PlannedQuery

from services.research.evidence_row import EvidenceRow


LinkBuilder = Callable[..., list[Any]]
RouteBuilder = Callable[[set[str], str], tuple[str, str, bool]]
HintMatcher = Callable[[str, bool], bool]


class EvidenceFetcher(Protocol):
    """Given a planned query, return canonical evidence rows."""

    def __call__(self, planned: PlannedQuery) -> list[EvidenceRow]: ...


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
    pending, but it may not be enabled or selected by default: a user-facing
    source that can do nothing is rejected at construction.

    enabled_by_default  -- routed when the user has not chosen sources.
    selected_by_default -- preselected in the Newsroom selector.
    The selector offers every source that has an adapter (``has_adapter``),
    so a source can be offered for explicit request while never being routed
    or fetched unasked.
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
        if offered and not self.has_adapter:
            raise ValueError(
                f"source {self.key!r} is offered to users but has neither a "
                "link_builder nor a fetch, so selecting it does nothing; give it "
                "one, or set enabled_by_default=False and selected_by_default="
                "False until its adapter lands"
            )

    @property
    def has_adapter(self) -> bool:
        return self.link_builder is not None or self.fetch is not None

    @property
    def can_supply_evidence(self) -> bool:
        return self.fetch is not None
