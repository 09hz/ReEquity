"""The one economic-series model (bd ReEquity-liz.11).

Before this module ReEquity had three independent FRED observation fetchers and
no series model at all. Each returned a bare ``list[dict]`` and they did not
even agree on ORDER: ``research_analyst_gap_fill`` asked FRED for
``sort_order=desc`` and indexed ``[0]`` as "latest", while
``evidence_hydration`` and ``download_fred_macro`` returned ascending rows and
indexed ``[-1]``. Nothing in the shape itself said which you were holding, so
the two conventions coexisted silently. AGENTS.md rule 6 calls that a bug, not
a migration.

So ascending order is an INVARIANT here, checked in ``__post_init__`` -- not a
docstring promise. Out-of-order or duplicate dates raise ``ValueError``. The
wrong order is unrepresentable rather than merely discouraged.

Revisions and vintages
----------------------
Out of scope for this slice, by owner decision. ``Observation.vintage`` exists
so the field never has to be retrofitted into a frozen dataclass that
consumers already unpack, and stays ``None`` for every source that does not
expose one -- which today is all of them. ``EconomicSeries.revision_basis`` is
the literal string ``REVISED_LATEST``: every observation is the latest revised
figure the source currently publishes, NOT the number that was first printed on
its release date. Consumers must be able to surface that, because a chart of
revised history is not what a reader of the original release saw. There is no
ALFRED fetch, no vintage parameter and no as-of query.
"""

from __future__ import annotations

from dataclasses import dataclass, replace

#: Frequencies this layer understands. ``""`` means the source did not say.
FREQUENCIES = ("D", "W", "M", "Q", "A")

#: The only revision basis this slice produces. See the module docstring.
REVISED_LATEST = "revised-latest"


@dataclass(frozen=True)
class Observation:
    """One dated value in an economic series."""

    date: str
    value: float
    vintage: str | None = None


@dataclass(frozen=True)
class EconomicSeries:
    """A single economic time series, always ascending by date.

    ``first_observation`` / ``last_observation`` are properties rather than
    stored fields: a stored copy is a second source of truth for the same fact
    and goes stale the moment anything builds a derived series with
    ``dataclasses.replace``.
    """

    source: str
    series_id: str
    title: str
    units: str
    seasonal_adjustment: str
    frequency: str
    observations: tuple[Observation, ...]
    source_url: str
    retrieved_at: str
    revision_basis: str = REVISED_LATEST

    def __post_init__(self) -> None:
        if self.frequency not in FREQUENCIES and self.frequency != "":
            raise ValueError(
                f"{self.series_id or 'series'}: frequency {self.frequency!r} is not one of "
                f"{FREQUENCIES} or '' for unknown"
            )
        previous = ""
        for index, observation in enumerate(self.observations):
            if not isinstance(observation, Observation):
                raise TypeError(
                    f"{self.series_id or 'series'}: observations[{index}] is "
                    f"{type(observation).__name__}, not an Observation"
                )
            date = observation.date
            if date <= previous:
                raise ValueError(
                    f"{self.series_id or 'series'}: observations must ascend by date with no "
                    f"duplicates; observations[{index}] is {date!r} after {previous!r}. "
                    "Three FRED fetchers disagreed on order before this invariant existed "
                    "(bd ReEquity-liz.11) -- sort ascending at the boundary, do not pass "
                    "descending rows in."
                )
            previous = date

    @property
    def first_observation(self) -> Observation | None:
        return self.observations[0] if self.observations else None

    @property
    def last_observation(self) -> Observation | None:
        return self.observations[-1] if self.observations else None

    @property
    def values(self) -> tuple[float, ...]:
        return tuple(observation.value for observation in self.observations)

    @property
    def dates(self) -> tuple[str, ...]:
        return tuple(observation.date for observation in self.observations)

    def with_observations(self, observations: tuple[Observation, ...], **changes: str) -> EconomicSeries:
        """A derived series over the same identity. Re-validates the invariant."""
        return replace(self, observations=tuple(observations), **changes)
