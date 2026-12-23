"""Economic series: one model, one FRED fetch path, transforms computed once.

bd ReEquity-liz.11 slice A. See ``models`` for why ascending order is an
invariant rather than a convention, ``align`` for why upsampling is refused,
and ``fred_series`` for the three fetchers this package replaced.
"""

from __future__ import annotations

from .align import align, align_to_coarsest
from .fred_series import (
    FredSeriesError,
    clear_series_cache,
    fetch_fred_observation_rows,
    fetch_fred_series,
)
from .models import FREQUENCIES, REVISED_LATEST, EconomicSeries, Observation
from .transforms import change, index_to_100, level, pct_change, rolling_mean, yoy

__all__ = [
    "FREQUENCIES",
    "REVISED_LATEST",
    "EconomicSeries",
    "FredSeriesError",
    "Observation",
    "align",
    "align_to_coarsest",
    "change",
    "clear_series_cache",
    "fetch_fred_observation_rows",
    "fetch_fred_series",
    "index_to_100",
    "level",
    "pct_change",
    "rolling_mean",
    "yoy",
]
