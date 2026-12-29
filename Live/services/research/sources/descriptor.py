from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from typing import TYPE_CHECKING, Any, Callable, Protocol

if TYPE_CHECKING:
    from services.research.query_planner import PlannedQuery
    from services.research.series import EconomicSeries
    from services.research.source_health import HealthCheck

from services.research.evidence_row import EvidenceRow


LinkBuilder = Callable[..., list[Any]]
RouteBuilder = Callable[[set[str], str], tuple[str, str, bool]]
HintMatcher = Callable[[str, bool], bool]


class EvidenceFetcher(Protocol):
    """Given a planned query, return canonical evidence rows."""

    def __call__(self, planned: PlannedQuery) -> list[EvidenceRow]: ...


class SeriesFetcher(Protocol):
    """Given a series id, return one economic series (bd ReEquity-liz.11).

    A different capability from ``EvidenceFetcher``, not a variant of it:
    evidence answers "what is relevant to this question", a series answers
    "give me this exact series, charted". FRED, BLS, BEA, Treasury and the
    World Bank each have an implementation in
    ``services.research.series``; every other descriptor leaves this ``None``,
    and absence is ``None`` rather than a stub that raises.
    """

    def __call__(self, series_id: str, **options: object) -> EconomicSeries: ...


def _default_route(topics: set[str], name: str) -> tuple[str, str, bool]:
    return "low", f"{name} may be useful for broad context.", True


def _no_hint(query: str, has_ticker: bool) -> bool:
    return False


class SourceAuthority(str, Enum):
    """What the publisher IS, not how useful the source is."""

    PRIMARY = "primary"  # the issuer/regulator itself: SEC EDGAR, Fed, BLS
    OFFICIAL = "official"  # official statistics or an exchange
    ESTABLISHED = "established"  # a named publication with an editorial masthead
    AGGREGATOR = "aggregator"  # republishes other people's reporting
    UNRATED = "unrated"  # DEFAULT -- nobody has judged this source


@dataclass(frozen=True)
class ChartableSeries:
    """One curated series a source can chart."""

    series_id: str
    label: str
    group: str
    frequency: str = ""  # publisher's release frequency, "" if unknown


@dataclass(frozen=True)
class CountrySeries:
    """How a source names one indicator for one country (bd ReEquity-liz.12.3).

    Only a source whose series id really is an (indicator, country) pair has
    one. ``series_id`` builds that id, so the spelling stays with the fetcher
    that parses it. ``indicators`` and ``countries`` are curated choices for
    the comparison screen, not the source's whole catalogue.
    """

    series_id: Callable[[str, str], str]  # (country code, indicator) -> series id
    indicators: tuple[ChartableSeries, ...]
    countries: tuple[tuple[str, str], ...]  # (code, name)


@dataclass(frozen=True)
class FeedSpec:
    """One RSS/Atom feed published by a source.

    Trust is deliberately absent: a feed is as authoritative as the descriptor
    that publishes it (``SourceDescriptor.authority``, bd ReEquity-d9i).
    """

    key: str
    source: str  # display name stamped on each item
    url: str
    category: str = ""  # "" means the publishing descriptor's category
    poll_minutes: float = 0  # minimum minutes between fetches; 0 = every refresh
    enabled: bool = True


@dataclass(frozen=True)
class DiagnosticsSpec:
    """How a source reports itself in the AI tool-router diagnostics.

    Only what the catalog cannot already say. The env var comes from the
    descriptor's ``health_check`` and "official" from the policy layer, so
    neither is repeated here.
    """

    name: str  # the tool's label in the diagnostics report
    auto_fetch_allowed: bool = False
    config_hint: str = ""
    notes: tuple[str, ...] = field(default_factory=tuple)
    # What one row from this tool holds, so the router's legacy bridge knows
    # which fields to lift: "company_facts" (one XBRL fact) or "timeseries"
    # (latest/prior observations). "" means nothing beyond the generic fields.
    evidence_shape: str = ""


@dataclass(frozen=True)
class PlanRule:
    """One step the AI research plan adds for this source.

    ``topic`` names a term set owned by the research plan
    (``services.ai.tool_router.research_plan``); the special topic
    ``"default"`` applies only when no other rule matched.
    """

    topic: str
    reason: str
    evidence_goal: str
    priority: int


@dataclass(frozen=True)
class SourceDescriptor:
    """One research source.

    link_builder -- given a query, produce search URLs a human can click.
    fetch        -- given a query, return evidence.
    fetch_series -- given a series id, return a charted economic series.
    feeds        -- news feeds this publisher offers. Not an adapter either:
                    a feed cannot answer a query.
    health_check -- how to ask whether the source answers and accepts its key.
    series_catalog -- CURATED EXAMPLES of series ids for ``fetch_series``, not
                    the source's full catalogue. A user may still enter any
                    series id the source accepts.

    ``fetch_series`` is NOT an adapter for ``has_adapter`` purposes. A source
    that can only hand back a series the user already named cannot answer a
    research question, so offering it in the selector on that basis alone would
    put a source in front of the user that does nothing when picked. Adding a
    series capability therefore changes nothing about which sources are
    offered, enabled or routed (bd ReEquity-liz.11).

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
    authority: SourceAuthority = SourceAuthority.UNRATED
    link_builder: LinkBuilder | None = None
    fetch: EvidenceFetcher | None = None
    fetch_series: SeriesFetcher | None = None
    series_catalog: tuple[ChartableSeries, ...] = field(default_factory=tuple)
    # Set only where one indicator can be fetched per country; None elsewhere.
    country_series: CountrySeries | None = None
    feeds: tuple[FeedSpec, ...] = field(default_factory=tuple)
    health_check: HealthCheck | None = None
    aliases: tuple[str, ...] = field(default_factory=tuple)
    requires_key: bool = False
    enabled_by_default: bool = True
    priority: int = 50
    selector_label: str | None = None
    route_name: str | None = None
    # The name the AI tool router's policy layer stamps on decisions and
    # evidence rows ("SEC", "Federal Reserve"). Explicit so that renaming a UI
    # label cannot rename the router's source family; None falls back to the
    # selector's own order, selector_label then display_name.
    policy_name: str | None = None
    diagnostics: DiagnosticsSpec | None = None
    plan_rules: tuple[PlanRule, ...] = field(default_factory=tuple)
    # Lowercase substrings by which a Newsroom row's free text (its source,
    # publisher, title or url) names this source. A row whose source is one of
    # these sources counts as evidence even without a link; for an official
    # source a publisher string naming it marks a primary record. Empty means
    # the Newsroom never names the source in free text, so it is recognized
    # only by an exact name through ``catalog.get``.
    newsroom_markers: tuple[str, ...] = field(default_factory=tuple)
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
    def policy_label(self) -> str:
        return self.policy_name or self.selector_label or self.display_name

    @property
    def is_official(self) -> bool:
        """The publisher is an issuer, regulator or official statistics body."""
        return self.authority in (SourceAuthority.PRIMARY, SourceAuthority.OFFICIAL)

    @property
    def has_adapter(self) -> bool:
        return self.link_builder is not None or self.fetch is not None

    @property
    def can_supply_evidence(self) -> bool:
        return self.fetch is not None

    @property
    def has_series(self) -> bool:
        return self.fetch_series is not None
