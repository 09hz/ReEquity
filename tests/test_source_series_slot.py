"""A source can declare a series capability without changing what is offered.

bd ReEquity-liz.11. ``SourceDescriptor`` gained ``fetch_series`` so a consumer
asks the catalog "who can give me an economic series?" instead of importing
``fred_series`` by name -- importing modules by name is how three independent
FRED fetchers grew in the first place.

The risk the second half of this file covers: ``has_adapter`` drives what the
Newsroom selector OFFERS, and ``enabled_by_default`` drives what gets ROUTED
unasked. If ``fetch_series`` had been folded into ``has_adapter``, Treasury,
IMF and World Bank would silently change category the day they get a series
fetcher. Adding a capability must not move any of that today.
"""

from __future__ import annotations

import pytest

from services.research.series import EconomicSeries, fetch_fred_series
from services.research.sources import catalog
from services.research.sources.descriptor import SourceDescriptor


# The source sets as they stand with the series slot added. Exact sets, not
# subsets: the point is that nothing MOVED, so a new arrival should make a
# person look at this list.
OFFERED_IN_SELECTOR = frozenset(
    {"fred", "sec", "bls", "bea", "fed", "treasury", "imf", "worldbank", "wef", "news", "openalex"}
)
ENABLED_BY_DEFAULT = frozenset(
    {"fred", "sec", "bls", "bea", "fed", "treasury", "imf", "worldbank", "wef", "news"}
)
SELECTED_BY_DEFAULT = frozenset({"fred", "sec", "bls", "bea", "fed", "news"})
CAN_SUPPLY_EVIDENCE = frozenset({"openalex"})


def _keys(predicate) -> frozenset[str]:
    return frozenset(source.key for source in catalog.all_sources() if predicate(source))


def test_fred_declares_the_series_capability() -> None:
    fred = catalog.get("fred")
    assert fred.has_series is True
    assert fred.fetch_series is fetch_fred_series


def test_fred_is_the_only_source_with_a_series_fetcher_today() -> None:
    """BLS, BEA and Treasury can all serve one; none has an implementation yet."""
    assert _keys(lambda source: source.has_series) == frozenset({"fred"})


def test_every_other_source_leaves_the_slot_none_rather_than_stubbed() -> None:
    """Absence is None, never a stub that raises or returns an empty series."""
    for source in catalog.all_sources():
        if source.key != "fred":
            assert source.fetch_series is None, source.key


def test_the_series_capability_is_reachable_through_the_catalog(monkeypatch) -> None:
    """The integration that matters: a consumer never imports fred_series.

    Offline -- the fetch is reached through the descriptor and then stubbed.
    """
    from services.research.series import fred_series

    monkeypatch.setattr(fred_series, "DEFAULT_CACHE_TTL_SECONDS", 0)
    monkeypatch.setattr(
        fred_series,
        "_read_url",
        lambda url, *, accept, timeout_seconds: "observation_date,UNRATE\n2025-01-01,4.1\n",
    )
    fetcher = catalog.get("fred").fetch_series
    assert fetcher is not None
    series = fetcher("UNRATE")
    assert isinstance(series, EconomicSeries)
    assert series.series_id == "UNRATE"
    assert series.values == (4.1,)


# --------------------------------------------------------------------------
# nothing about offering, enabling or routing moved
# --------------------------------------------------------------------------

def test_a_series_fetcher_is_not_an_adapter() -> None:
    """A source that can only serve a series the user already named cannot
    answer a research question, so it must not be offered on that basis."""
    descriptor = SourceDescriptor(
        key="seriesprobe",
        display_name="Series Probe",
        category="macro_data",
        homepage_url="https://example.invalid/",
        description="Series only.",
        ai_use="Never.",
        fetch_series=fetch_fred_series,
        enabled_by_default=False,
        selected_by_default=False,
    )
    assert descriptor.has_series is True
    assert descriptor.has_adapter is False
    assert descriptor.can_supply_evidence is False


def test_a_series_only_source_may_not_be_offered_by_default() -> None:
    """The existing __post_init__ contract is intact."""
    with pytest.raises(ValueError) as caught:
        SourceDescriptor(
            key="seriesprobe",
            display_name="Series Probe",
            category="macro_data",
            homepage_url="https://example.invalid/",
            description="Series only.",
            ai_use="Never.",
            fetch_series=fetch_fred_series,
            selected_by_default=True,
        )
    assert "has neither a link_builder nor a fetch" in str(caught.value)


def test_the_offered_enabled_and_routed_sets_are_unchanged() -> None:
    assert _keys(lambda source: source.has_adapter) == OFFERED_IN_SELECTOR
    assert _keys(lambda source: source.enabled_by_default) == ENABLED_BY_DEFAULT
    assert _keys(lambda source: source.selected_by_default) == SELECTED_BY_DEFAULT
    assert _keys(lambda source: source.can_supply_evidence) == CAN_SUPPLY_EVIDENCE


def test_fred_remains_a_link_source_and_not_an_evidence_fetcher() -> None:
    """Specifically: wiring fetch_series must not have made FRED a fetch source,
    which would start routing FRED evidence rows through the Newsroom."""
    fred = catalog.get("fred")
    assert fred.fetch is None
    assert fred.can_supply_evidence is False
    assert fred.link_builder is not None
