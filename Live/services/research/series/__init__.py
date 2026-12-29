"""Economic series: one model, one fetch path per source, transforms once.

bd ReEquity-liz.11. Slice A built the model, the transforms, the alignment
rules and the FRED fetcher; slice B added BLS, Treasury Fiscal Data, the World
Bank and BEA behind the same ``EconomicSeries`` and the same
``SourceDescriptor.fetch_series`` slot.

Start at ``models`` for why ascending order is an invariant rather than a
convention, ``align`` for why upsampling is refused, ``ordering`` for the one
place anything in this package sorts, ``transport`` for the one HTTP seam and
the one cache, and each ``*_series`` module for what its source does with
frequencies, keys and paging.

IMF is deliberately absent. Its legacy ``dataservices.imf.org`` SDMX endpoint
did not answer at all when slice B measured it, and the current
``api.imf.org`` path returned 404 for the documented form, so there is no
response to write a parser against. A guessed parser would be worse than no
fetcher, so the IMF descriptor keeps ``fetch_series=None``.
"""

from __future__ import annotations

from .align import align, align_to_coarsest
from .bea_series import BeaSeriesError, clear_bea_cache, fetch_bea_series
from .bls_series import (
    BlsSeriesError,
    clear_bls_cache,
    fetch_bls_series,
    fetch_bls_series_batch,
)
from .fred_series import (
    FredSeriesError,
    FredSeriesMetadata,
    clear_series_cache,
    fetch_fred_observation_rows,
    fetch_fred_series,
    fetch_fred_series_metadata,
)
from .models import FREQUENCIES, REVISED_LATEST, EconomicSeries, Observation
from .ordering import ascending, frequency_from_dates
from .transforms import change, index_to_100, level, pct_change, rolling_mean, yoy
from .transport import SeriesCache, SeriesFetchError
from .treasury_series import (
    TreasurySeriesError,
    clear_treasury_cache,
    fetch_treasury_series,
)
from .worldbank_series import (
    WorldBankSeriesError,
    clear_worldbank_cache,
    fetch_worldbank_series,
    worldbank_series_id,
)


def clear_all_series_caches() -> None:
    """Drop every source's cached series.

    One call rather than five, so a refresh cannot half-happen by forgetting
    one. The per-source clears stay exported for a test that only wants one.
    """
    clear_series_cache()
    clear_bls_cache()
    clear_treasury_cache()
    clear_worldbank_cache()
    clear_bea_cache()


__all__ = [
    "FREQUENCIES",
    "REVISED_LATEST",
    "BeaSeriesError",
    "BlsSeriesError",
    "EconomicSeries",
    "FredSeriesError",
    "FredSeriesMetadata",
    "Observation",
    "SeriesCache",
    "SeriesFetchError",
    "TreasurySeriesError",
    "WorldBankSeriesError",
    "align",
    "align_to_coarsest",
    "ascending",
    "change",
    "clear_all_series_caches",
    "clear_bea_cache",
    "clear_bls_cache",
    "clear_series_cache",
    "clear_treasury_cache",
    "clear_worldbank_cache",
    "fetch_bea_series",
    "fetch_bls_series",
    "fetch_bls_series_batch",
    "fetch_fred_observation_rows",
    "fetch_fred_series",
    "fetch_fred_series_metadata",
    "fetch_treasury_series",
    "fetch_worldbank_series",
    "frequency_from_dates",
    "index_to_100",
    "level",
    "pct_change",
    "rolling_mean",
    "worldbank_series_id",
    "yoy",
]
