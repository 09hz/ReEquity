"""A source can declare a series capability without changing what is offered.

bd ReEquity-liz.11. ``SourceDescriptor`` gained ``fetch_series`` so a consumer
asks the catalog "who can give me an economic series?" instead of importing
``fred_series`` by name -- importing modules by name is how three independent
FRED fetchers grew in the first place. Slice B added BLS, BEA, Treasury and
the World Bank behind the same slot.

The risk the second half of this file covers: ``has_adapter`` drives what the
Newsroom selector OFFERS, and ``enabled_by_default`` drives what gets ROUTED
unasked. If ``fetch_series`` had been folded into ``has_adapter``, Treasury,
IMF and World Bank would silently change category the day they get a series
fetcher. Adding a capability must not move any of that today.
"""

from __future__ import annotations

import pytest

from services.research.series import (
    EconomicSeries,
    fetch_bea_series,
    fetch_bls_series,
    fetch_fred_series,
    fetch_treasury_series,
    fetch_worldbank_series,
)
from services.research.sources import catalog
from services.research.sources.descriptor import SourceDescriptor


# The source sets as they stand with the series slot added. Exact sets, not
# subsets: the point is that nothing MOVED, so a new arrival should make a
# person look at this list.
#
# DELIBERATE CHANGE, bd ReEquity-liz.4: "news" left all three sets. It was the
# aggregator route (news.google.com) in an otherwise primary/official design,
# and it was offered, enabled and preselected. Its link_builder and route are
# gone, so it is no longer offered, routed or preselected -- which is the
# behaviour change that bead exists to make, not a test bent to fit the code.
# The descriptor itself remains as the publisher bucket for user-configured
# feeds; tests/test_news_comes_from_publishers_not_aggregators.py pins that.
# AGENTS.md rule 5: stated here rather than edited silently.
OFFERED_IN_SELECTOR = frozenset(
    {"fred", "sec", "bls", "bea", "fed", "treasury", "imf", "worldbank", "wef", "openalex"}
)
ENABLED_BY_DEFAULT = frozenset(
    {"fred", "sec", "bls", "bea", "fed", "treasury", "imf", "worldbank", "wef"}
)
SELECTED_BY_DEFAULT = frozenset({"fred", "sec", "bls", "bea", "fed"})
CAN_SUPPLY_EVIDENCE = frozenset({"openalex"})

#: Sources with a series fetcher. FRED landed in slice A; BLS, BEA, Treasury
#: and the World Bank in slice B. IMF is absent ON PURPOSE -- its legacy SDMX
#: endpoint did not answer at all when slice B measured it, so there is no real
#: response to write a parser against and a guessed one would be worse than
#: none. An exact set, not a subset: a new arrival must make a person read this.
HAS_SERIES = frozenset({"fred", "bls", "bea", "treasury", "worldbank"})

#: Which function each one declares. Pinned by identity so a descriptor cannot
#: be pointed at a lookalike wrapper without this test noticing.
SERIES_FETCHERS = {
    "fred": fetch_fred_series,
    "bls": fetch_bls_series,
    "bea": fetch_bea_series,
    "treasury": fetch_treasury_series,
    "worldbank": fetch_worldbank_series,
}


def _keys(predicate) -> frozenset[str]:
    return frozenset(source.key for source in catalog.all_sources() if predicate(source))


def test_fred_declares_the_series_capability() -> None:
    fred = catalog.get("fred")
    assert fred.has_series is True
    assert fred.fetch_series is fetch_fred_series


def test_exactly_the_implemented_sources_declare_a_series_fetcher() -> None:
    """DELIBERATE CHANGE, bd ReEquity-liz.11 slice B.

    This assertion used to read ``== frozenset({"fred"})`` with the docstring
    "BLS, BEA and Treasury can all serve one; none has an implementation yet."
    Slice B gave four of them one, so the old assertion states something that is
    no longer true about the world. It is replaced rather than deleted, and the
    replacement is still an EXACT set for the same reason the original was: this
    file says "a new arrival should make a person look at this list".

    AGENTS.md rule 5 forbids fixing a failing test by editing it to match the
    code. The rule's own escape hatch is a test that is genuinely wrong, changed
    deliberately with the reason stated -- which is this, and only this. The
    behavioural pins in this file, ``OFFERED_IN_SELECTOR`` /
    ``ENABLED_BY_DEFAULT`` / ``SELECTED_BY_DEFAULT`` / ``CAN_SUPPLY_EVIDENCE``,
    were NOT touched and still pass unchanged, which is the evidence that
    wiring four fetchers moved nothing a user sees.
    """
    assert _keys(lambda source: source.has_series) == HAS_SERIES


def test_each_fetcher_slot_holds_the_function_it_claims() -> None:
    for key, fetcher in SERIES_FETCHERS.items():
        assert catalog.get(key).fetch_series is fetcher, key


def test_every_other_source_leaves_the_slot_none_rather_than_stubbed() -> None:
    """Absence is None, never a stub that raises or returns an empty series.

    IMF is the one that matters here: it is a source that COULD serve a series
    and deliberately does not, so it must read as None rather than as a stub
    that raises when called.
    """
    for source in catalog.all_sources():
        if source.key not in HAS_SERIES:
            assert source.fetch_series is None, source.key
    assert catalog.get("imf").fetch_series is None
    assert catalog.get("imf").has_series is False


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
